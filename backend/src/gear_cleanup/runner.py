"""Streaming inventory selection and bounded sale orchestration.

This module executes an injected port, never a prerecorded click list. Targets
come from a previously reviewed manifest. Select-only mode keeps every verified
selection through the end of the list. Sell mode sells each full batch immediately.

Port contract (all coordinates are client-relative):
* ``capture()`` returns a settled ``View`` with GLOBAL selection count, including
  offscreen items. ``page_signature`` excludes checkmarks/animations but changes
  with visible item order or geometry. Scope changes invalidate the run.
* ``click_card(card)`` toggles this unselected target AND verifies its newly
  visible detail against the manifest. On mismatch it may raise
  ``SafeSelectionSkip`` if no click was sent or after proving a toggle was undone. Otherwise
  it returns False. If selection remains uncertain, the runner freezes clicks
  and sales, then surveys the remaining inventory with capture_scan/scroll_scan.
  Numeric-prefilter evidence never authorizes sale.
* ``scroll()`` advances with overlap. A single-row wheel confirms an apparently
  stationary viewport before declaring the filtered list exhausted. The legacy-named ``rewind()`` is a
  compatibility no-op preserving the user's prepared viewport. It is called
  only at startup, never after a sale. This is deliberately a ONE-WAY scan:
  deletion reflow may leave targets unvisited, which is reported as remaining
  instead of searching backward or making a second pass.
* ``open_sale()`` opens the sale dialog; ``confirm_sale()`` submits exactly once.
  Success is only established later by inventory and selection counts.
* ``cancelled()`` is checked before every input action and observation poll.

Unknown identities, ambiguous duplicates, protected cards and stale manifests
must not be exposed as actionable cards by the port. This runner independently
checks target membership, duplicate keys, selection totals and transaction state.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field, replace
import time
from typing import Callable, Iterable, Literal, Protocol


@dataclass(frozen=True)
class Card:
    key: str | None
    box: tuple[int, int, int, int]
    selected: bool = False
    actionable: bool = True
    reason: str = ""
    # An observed print can anchor the scrolling list without identifying a
    # sale target. Selection, detail validation and Card equality ignore it.
    scroll_print: tuple = field(default=(), compare=False, repr=False)


@dataclass(frozen=True)
class View:
    state: Literal["inventory", "sale_confirm", "unknown"]
    cards: tuple[Card, ...] = ()
    selected_count: int | None = None
    inventory_count: int | None = None
    page_signature: str = ""
    end_of_list: bool = False
    sale_count: int | None = None
    sale_count_source: Literal["dialog", "verified_selection"] = "dialog"
    scope_signature: str = ""


class CleanupPort(Protocol):
    def capture(self) -> View: ...
    def capture_scan(self) -> View: ...
    def click_card(self, card: Card) -> bool: ...
    def scroll(self, one_row: bool = False) -> bool: ...
    def scroll_scan(self, one_row: bool = False) -> bool: ...
    def rewind(self) -> bool: ...
    def open_sale(self) -> bool: ...
    def confirm_sale(self) -> bool: ...
    def cancelled(self) -> bool: ...


class SafeSelectionSkip(Exception):
    """A candidate left unchecked, either without input or after verified undo.

    Only ``click_card`` may raise this, after verifying the same item is now
    unchecked and the GLOBAL selection count has returned to its prior value.
    Uncertain undo/input must return False or raise a different exception.
    The runner independently recaptures and checks restoration before moving on.
    """

    def __init__(self, reason: str, *, input_sent: bool = True):
        self.reason = str(reason)
        self.input_sent = input_sent
        super().__init__(self.reason)


@dataclass(frozen=True)
class RunConfig:
    batch_size: int = 20  # Maximum items per sale. Applies only in sell mode.
    mode: Literal["select_only", "sell"] = "select_only"
    max_pages: int = 500
    max_actions: int = 10000
    settle_attempts: int = 5
    poll_interval: float = 0.1

    def __post_init__(self):
        if type(self.batch_size) is not int or not 1 <= self.batch_size <= 20:
            raise ValueError("batch_size must be between 1 and 20")
        if self.mode not in ("select_only", "sell"):
            raise ValueError("mode must be select_only or sell")
        for name in ("max_pages", "max_actions", "settle_attempts"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(name + " must be a positive integer")
        if not 0 <= self.poll_interval <= 2:
            raise ValueError("poll_interval must be between 0 and 2 seconds")


@dataclass(frozen=True)
class RunResult:
    status: str
    reason: str
    sold_keys: tuple[str, ...]
    selected_keys: tuple[str, ...]
    remaining_keys: tuple[str, ...]
    pages: int
    actions: int
    uncertain_action: bool = False
    reached_end: bool = False
    scan_only_reason: str = ""
    seen_remaining_keys: tuple[str, ...] = ()
    uncertain_keys: tuple[str, ...] = ()

    def to_dict(self):
        return asdict(self)


class _Halt(Exception):
    def __init__(self, reason, *, status="stopped", uncertain=False):
        self.reason, self.status, self.uncertain = reason, status, uncertain


class CleanupRunner:
    """Single-use executor; errors preserve the current selection for review."""

    def __init__(self, port: CleanupPort, target_keys: Iterable[str],
                 config: RunConfig | None = None,
                 event_callback: Callable[[dict], None] | None = None):
        keys = tuple(target_keys)
        if any(not isinstance(key, str) or not key.strip() for key in keys):
            raise ValueError("target keys must be nonempty strings")
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate target keys")
        self.port, self.targets = port, frozenset(keys)
        self.config, self.event_callback = config or RunConfig(), event_callback
        self.pending: list[str] = []
        self.sold: list[str] = []
        self.skipped: set[str] = set()
        self.scan_candidates: set[str] = set()
        self.scan_only_reason = ""
        self.reached_end = False
        self.pages = self.actions = 0
        self.scope = ""
        self.inventory_count: int | None = None
        self._used = False
        self._input_in_flight = False
        self._confirm_submitted = False
        self._selection_unverified: str | None = None
        self._sale_in_progress = False

    def _emit(self, kind, **data):
        if self.event_callback:
            self.event_callback({"event": kind, "selected": len(self.pending),
                                 "sold": len(self.sold), **data})

    def _check_cancel(self):
        if self.port.cancelled():
            raise _Halt("cancelled", status="cancelled",
                        uncertain=self._input_in_flight or self._confirm_submitted or bool(self._selection_unverified))

    def _capture(self):
        self._check_cancel()
        capture = getattr(self.port, "capture_scan", self.port.capture) if self.scan_only_reason else self.port.capture
        view = capture()
        if not isinstance(view, View):
            raise _Halt("invalid_capture_type")
        if self.scope and view.scope_signature and view.scope_signature != self.scope:
            raise _Halt("filter_or_scope_changed")
        return view

    def _action(self, name, *args):
        self._check_cancel()
        if self.actions >= self.config.max_actions:
            raise _Halt("action_limit_reached")
        self.actions += 1
        self._input_in_flight = True
        self._emit("action", name=name)
        try:
            action = getattr(self.port, name)
            if self.scan_only_reason:
                if name != "scroll":
                    raise _Halt("only_wheel_allowed_during_scan")
                action = getattr(self.port, "scroll_scan", action)
            ok = action(*args)
        except SafeSelectionSkip:
            self._input_in_flight = False
            raise
        if ok is not True:
            raise _Halt(name + "_failed", uncertain=True)
        self._input_in_flight = False

    def _wait(self, predicate, failure, *, uncertain=True):
        last = None
        for attempt in range(self.config.settle_attempts):
            last = self._capture()
            if predicate(last):
                return last
            if attempt + 1 < self.config.settle_attempts:
                time.sleep(self.config.poll_interval)
        raise _Halt(failure, uncertain=uncertain)

    def _validate(self, view, *, expected_keys=None, expected_inventory=None):
        if view.state != "inventory":
            raise _Halt("inventory_not_visible")
        if not isinstance(view.page_signature, str) or not view.page_signature:
            raise _Halt("page_identity_missing")
        if not isinstance(view.scope_signature, str) or not view.scope_signature:
            raise _Halt("scope_identity_missing")
        if view.scope_signature != self.scope:
            raise _Halt("filter_or_scope_changed")
        if self.scan_only_reason:
            # Only the anchored inventory grid/scope is required to send a wheel.
            # Preserve the original uncertainty if the check counter disappears.
            counts = Counter(c.key for c in view.cards if isinstance(c, Card) and c.key)
            self.scan_candidates.update(c.key for c in view.cards if isinstance(c, Card)
                                        and c.key in self.targets and c.key != self._selection_unverified
                                        and c.key not in self.skipped and c.actionable and not c.selected
                                        and counts[c.key] == 1)
            return
        if type(view.selected_count) is not int or view.selected_count < 0:
            raise _Halt("global_selection_count_unreadable")
        if type(view.inventory_count) is not int or view.inventory_count < 0:
            raise _Halt("inventory_count_unreadable")
        if view.selected_count > view.inventory_count:
            raise _Halt("impossible_selection_count")
        keys = set(self.pending if expected_keys is None else expected_keys)
        inventory = self.inventory_count if expected_inventory is None else expected_inventory
        if view.selected_count != len(keys):
            raise _Halt("global_selection_count_mismatch", uncertain=bool(keys))
        if inventory is not None and view.inventory_count != inventory:
            raise _Halt("inventory_changed_outside_sale")
        boxes, selected_keys = set(), []
        for card in view.cards:
            if not isinstance(card, Card):
                raise _Halt("invalid_card")
            if (not isinstance(card.box, tuple) or len(card.box) != 4
                    or any(type(v) is not int for v in card.box)):
                raise _Halt("invalid_card_box")
            left, top, right, bottom = card.box
            if not (0 <= left < right <= 1280 and 0 <= top < bottom <= 720):
                raise _Halt("invalid_card_box")
            if card.box in boxes:
                raise _Halt("duplicate_card_box")
            boxes.add(card.box)
            if card.selected:
                if card.key not in keys:
                    raise _Halt("unexpected_visible_selection", uncertain=True)
                selected_keys.append(card.key)
            elif card.key in keys:
                raise _Halt("pending_target_seen_unselected", uncertain=True)
        if len(selected_keys) != len(set(selected_keys)):
            raise _Halt("duplicate_selected_identity", uncertain=True)
        if len(selected_keys) > view.selected_count:
            raise _Halt("visible_selection_count_exceeds_total", uncertain=True)

    def _candidate(self, view):
        multiplicity = {}
        for card in view.cards:
            if card.key:
                multiplicity[card.key] = multiplicity.get(card.key, 0) + 1
        for card in view.cards:
            if (card.actionable is True and not card.selected
                    and card.key in self.targets and card.key not in self.sold
                    and card.key not in self.skipped
                    and card.key not in self.pending and multiplicity[card.key] == 1):
                return card
        return None

    def _after_safe_skip(self, before, card, skip):
        # The port either sent no input or already proved the target unchecked.
        # Re-read a transiently obscured check without sending another click.
        old_checks = {(c.box, c.key) for c in before.cards if c.selected}
        for attempt in range(self.config.settle_attempts):
            restored = self._capture()
            try:
                self._validate(restored)
            except _Halt as issue:
                obscured = (issue.reason in ("inventory_not_visible", "global_selection_count_unreadable",
                                             "inventory_count_unreadable") or
                            (issue.reason == "unexpected_visible_selection" and
                             all(c.key is None or c.key in self.pending for c in restored.cards if c.selected)))
                if not obscured or attempt + 1 == self.config.settle_attempts:
                    raise
            else:
                if not skip.input_sent:
                    return restored
                checks = {(c.box, c.key) for c in restored.cards if c.selected}
                unchecked = any(c.box == card.box and not c.selected for c in restored.cards)
                if checks == old_checks and unchecked and self._same_scroll_position(before, restored):
                    return restored
            if attempt + 1 < self.config.settle_attempts:
                time.sleep(self.config.poll_interval)
        raise _Halt("skip_undo_not_verified", uncertain=True)

    def _select(self, view, card):
        # Reacquire immediately before input. Never click a coordinate retained
        # across scroll, deletion, a user action, or a changed layout.
        fresh = self._capture()
        self._validate(fresh)
        if fresh.page_signature != view.page_signature or card not in fresh.cards:
            # No input has been sent. Discard the stale coordinates and use
            # only a newly verified candidate from two identical observations.
            settled = self._capture()
            self._validate(settled)
            if settled != fresh:
                self.skipped.add(card.key)
                self._emit("skipped_candidate", key=card.key, reason="unstable_before_input")
                return settled
            fresh = settled
            card = self._candidate(fresh)
            if card is None:
                return fresh
        self._selection_unverified = card.key
        try:
            self._action("click_card", card)
        except SafeSelectionSkip as skip:
            restored = self._after_safe_skip(fresh, card, skip)
            self._selection_unverified = None
            self.skipped.add(card.key)
            self._emit("skipped_candidate", key=card.key, reason=skip.reason)
            return restored
        expected = self.pending + [card.key]

        def applied(candidate):
            return (candidate.state == "inventory"
                    and candidate.selected_count == len(expected)
                    and candidate.page_signature == fresh.page_signature
                    and any(c.key == card.key and c.box == card.box and c.selected
                            for c in candidate.cards))

        after = self._wait(applied, "selection_not_verified")
        self._validate(after, expected_keys=expected)
        self.pending.append(card.key)
        self._selection_unverified = None
        self._emit("selected", key=card.key)
        return after

    def _rewind(self):
        self._action("rewind")
        view = self._wait(lambda v: v.state == "inventory", "rewind_not_verified")
        self._validate(view)
        self.pages += 1
        self._emit("page", signature=view.page_signature, position="preserved")
        return view

    @staticmethod
    def _same_scroll_position(first, second):
        """Recognize a fixed viewport even when one animated border drops out."""
        if first.page_signature == second.page_signature:
            return True
        # During a wheel the list moves as a unit. Two unique identified
        # cards in different rows at the same coordinates anchor its position.
        # This comparison never supplies coordinates or identity for a click.
        def anchors(view):
            cards = [(c.key or c.scroll_print, c) for c in view.cards if c.key or c.scroll_print]
            counts = Counter(token for token, _ in cards)
            return {token: c for token, c in cards if counts[token] == 1}

        old, new = anchors(first), anchors(second)
        matched_boxes = []
        identified_boxes = []
        for key in old.keys() & new.keys():
            a, b = old[key], new[key]
            if a.selected != b.selected or any(abs(x-y) > 1 for x, y in zip(a.box, b.box)):
                return False
            matched_boxes.append(a.box)
            if a.key is not None:
                identified_boxes.append(a.box)
        if not matched_boxes or max(box[1] for box in matched_boxes) < min(box[3] for box in matched_boxes):
            return False
        for old_token, a in old.items():
            for new_token, b in new.items():
                if old_token != new_token and abs(a.box[0]-b.box[0]) <= 1 and abs(a.box[1]-b.box[1]) <= 1:
                    return False
        if identified_boxes and max(b[1] for b in identified_boxes) >= min(b[3] for b in identified_boxes):
            return True
        # Ordinary gear may be absent from the export. Require four distinct
        # complete prints across columns and rows when target IDs cannot anchor it.
        return len(matched_boxes) >= 4 and max(b[0] for b in matched_boxes) - min(b[0] for b in matched_boxes) > 4

    def _after_scroll(self, previous, *, confirming_bottom=False):
        """After a successful wheel request, compare settled inventory views."""
        previous_read = None
        stationary_reads = 0
        attempts = max(2, self.config.settle_attempts)
        for attempt in range(attempts):
            last = self._capture()
            if last.state == "inventory":
                try:
                    self._validate(last)
                except _Halt as failure:
                    # A moving row may show a check before its identity is legible.
                    # Wait for another frame without sending an additional input.
                    if (failure.reason != "unexpected_visible_selection" or attempt + 1 == attempts
                            or any(c.selected and c.key is not None and c.key not in self.pending
                                   for c in last.cards)):
                        raise
                    previous_read = None
                    stationary_reads = 0
                    time.sleep(self.config.poll_interval)
                    continue
                if last.end_of_list:
                    return last
                settled = previous_read is not None and self._same_scroll_position(last, previous_read)
                stationary = self._same_scroll_position(last, previous)
                if settled and not stationary:
                    return last
                stationary_reads = stationary_reads + 1 if last.cards and stationary else 0
                previous_read = last
            else:
                stationary_reads = 0
                previous_read = None
            if attempt + 1 < attempts:
                time.sleep(self.config.poll_interval)
        if stationary_reads >= min(attempts, 3):
            if not confirming_bottom:
                # A delivered wheel can be ignored by the client. Probe one
                # row so recovery doesn't skip a screenful of unseen items.
                self._action("scroll", True)
                return self._after_scroll(last, confirming_bottom=True)
            self._emit("list_end", signature=last.page_signature, stable_reads=stationary_reads,
                       confirmation_wheel=True)
            return replace(last, end_of_list=True)
        raise _Halt("scroll_not_verified")

    def _advance(self, previous):
        self._action("scroll")
        view = self._after_scroll(previous)
        moved = not self._same_scroll_position(view, previous)
        self.pages += int(moved)
        self._emit("page", signature=view.page_signature, moved=moved)
        return view

    def _scan_rest(self, reason):
        self.scan_only_reason = reason
        self._input_in_flight = False
        self._emit("scan_only", reason=reason, key=self._selection_unverified)
        view = self._wait(lambda v: v.state == "inventory", "scan_inventory_unavailable")
        self._validate(view)
        while not view.end_of_list:
            self._check_cancel()
            if self.pages > self.config.max_pages:
                raise _Halt("page_limit_reached")
            view = self._advance(view)
        self.reached_end = True
        return self._result("scan_complete", "end_of_list_selection_unconfirmed", uncertain=True)

    def _sell(self, view):
        if self.config.mode != "sell" or not self.pending:
            raise _Halt("invalid_sale_request")
        fresh = self._capture()
        self._validate(fresh)
        if fresh.page_signature != view.page_signature:
            raise _Halt("page_changed_before_sale")
        before_count, batch = fresh.inventory_count, tuple(self.pending)
        self._sale_in_progress = True
        self._action("open_sale")
        modal = self._wait(lambda v: v.state == "sale_confirm", "sale_dialog_not_verified")
        if (type(modal.sale_count) is not int or modal.sale_count != len(batch)
                or modal.selected_count != len(batch)):
            raise _Halt("sale_dialog_count_mismatch")
        if modal.sale_count_source not in ("dialog", "verified_selection"):
            raise _Halt("sale_dialog_count_source_invalid")
        if modal.scope_signature != self.scope:
            raise _Halt("filter_or_scope_changed")
        # No retries of this action, including when a port returns failure after
        # the OS may already have delivered the click.
        self._confirm_submitted = True
        self._action("confirm_sale")
        expected_inventory = before_count - len(batch)

        def committed(candidate):
            return (candidate.state == "inventory" and candidate.selected_count == 0
                    and candidate.inventory_count == expected_inventory)

        after = self._wait(committed, "sale_outcome_uncertain")
        self._validate(after, expected_keys=(), expected_inventory=expected_inventory)
        self.inventory_count = expected_inventory
        self.pending.clear()
        self.sold.extend(batch)
        self._confirm_submitted = False
        self._sale_in_progress = False
        self._emit("sold_batch", keys=list(batch), count=len(batch))
        return after

    def _result(self, status, reason, uncertain=False):
        remaining = self.targets - set(self.sold) - set(self.pending)
        uncertain = bool(uncertain or self.scan_only_reason)
        return RunResult(status, reason, tuple(self.sold), tuple(self.pending), tuple(sorted(remaining)),
                         self.pages, self.actions, uncertain, self.reached_end, self.scan_only_reason,
                         tuple(sorted(self.scan_candidates & remaining)),
                         (self._selection_unverified,) if self._selection_unverified else ())

    def _process(self, view):
        while True:
            self._check_cancel()
            self._validate(view)
            if self.pages > self.config.max_pages:
                raise _Halt("page_limit_reached")
            if self.config.mode == "sell" and len(self.pending) == self.config.batch_size:
                view = self._sell(view)
                continue
            card = self._candidate(view)
            if card is not None:
                view = self._select(view, card)
                continue
            if view.end_of_list:
                self.reached_end = True
                if self.pending:
                    if self.config.mode == "select_only":
                        reason = "all_targets_selected" if len(self.pending) == len(self.targets) else "end_of_list_remainder"
                        return self._result("selection_ready", reason)
                    view = self._sell(view)
                    if self.targets <= set(self.sold):
                        return self._result("finished", "all_targets_sold")
                    # User explicitly prefers omissions to repeated search.
                    # A final short batch never causes a backward/second pass.
                    return self._result("finished", "filtered_list_exhausted")
                return self._result("finished", "all_targets_sold" if self.targets <= set(self.sold)
                                    else "filtered_list_exhausted")
            view = self._advance(view)

    def run(self) -> RunResult:
        if self._used:
            raise RuntimeError("CleanupRunner instances are single-use")
        self._used = True
        if not self.targets:
            return self._result("finished", "no_targets")
        try:
            view = self._wait(lambda frame: frame.state == "inventory", "inventory_not_visible",
                              uncertain=False)
            self.scope = view.scope_signature
            self.inventory_count = view.inventory_count
            self._validate(view)
            view = self._rewind()
            try:
                return self._process(view)
            except _Halt as issue:
                selection_issues = {
                    "click_card_failed", "selection_not_verified", "skip_undo_not_verified",
                    "unexpected_visible_selection",
                    "pending_target_seen_unselected", "duplicate_selected_identity",
                    "visible_selection_count_exceeds_total", "global_selection_count_mismatch",
                    "global_selection_count_unreadable", "impossible_selection_count",
                    "inventory_not_visible", "inventory_count_unreadable", "scroll_not_verified",
                    "scroll_failed",
                }
                if self.scan_only_reason or self._sale_in_progress or issue.reason not in selection_issues:
                    raise
                return self._scan_rest(issue.reason)
        except _Halt as stop:
            result = self._result(stop.status, stop.reason,
                                  stop.uncertain or self._input_in_flight or self._confirm_submitted
                                  or self._selection_unverified)
            self._emit("stopped", reason=result.reason, uncertain=result.uncertain_action)
            return result
        except Exception as error:
            # Treat port exceptions as an uncertain operation, not permission
            # to resume. A new run requires the user to inspect/clear selection.
            return self._result("error", type(error).__name__ + ": " + str(error),
                                self._input_in_flight or self._confirm_submitted or self._selection_unverified)
