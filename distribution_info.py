"""Offline access to the source code and third-party notices shipped with the app."""
from pathlib import Path
import shutil
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


def show(parent):
    folder = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent / "build_resources")) / "legal"
    win = tk.Toplevel(parent)
    win.title("라이선스 및 소스")
    win.transient(parent)
    body = ttk.Frame(win, padding=16)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="이 배포판은 EAB의 장비 정리 코드를 수정해 사용하며 GPLv3로 제공합니다. "
              "소스 압축 파일에는 이 버전의 프로그램, 인식 자료, 빌드 방법이 들어 있습니다. "
              "함께 제공하는 라이브러리의 저작권 및 이용 조건은 라이선스 모음에서 볼 수 있습니다.",
              wraplength=445, justify="left").pack(fill="x", pady=(0, 12))

    def export(name):
        target = filedialog.asksaveasfilename(parent=win, initialfile=name, defaultextension=".zip",
                                               filetypes=[("ZIP 파일", "*.zip")])
        if not target:
            return
        try:
            shutil.copyfile(folder / name, target)
        except OSError as err:
            messagebox.showerror("저장 실패", str(err), parent=win)
            return
        messagebox.showinfo("저장 완료", str(target), parent=win)

    for name, title in [("Source.zip", "이 버전 소스 저장"), ("Licenses.zip", "라이선스 모음 저장")]:
        ttk.Button(body, text=title, command=lambda n=name: export(n)).pack(side="left", padx=(0, 6))
