# -*- mode: python ; coding: utf-8 -*-
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

project = Path(SPECPATH).resolve()
backend = Path(os.environ['GEAR_APP_SOURCE'])
engine = project / 'engine'
runtime_data = [
    (os.environ['GEAR_BUILD_NODE'], 'runtime'),
    (str(project/'build_resources/policy-url.txt'), 'runtime'),
    (str(project/'build_resources/legal'), 'legal'),
    (str(backend/'assets/ocr/korean_PP-OCRv4_rec_mobile.onnx'), 'assets/ocr'),
]
for file in sorted(engine.rglob('*')):
    if file.is_file() and file.suffix in {'.json', '.js', '.cjs', '.html', '.css'}:
        runtime_data.append((str(file), str(file.parent.relative_to(project))))
for file in (backend/'images/gear_cleanup').glob('*.png'):
    runtime_data.append((str(file), 'images/gear_cleanup'))
runtime_data += collect_data_files('rapidocr_onnxruntime', includes=['config.yaml', 'models/*.onnx'])

a = Analysis([str(project/'main.py')], pathex=[str(project),str(backend)],
             binaries=collect_dynamic_libs('onnxruntime'), datas=runtime_data,
             hiddenimports=['cv2', 'onnxruntime', 'rapidocr_onnxruntime', 'PIL.ImageTk',
                            'src.finder.window_finder','src.finder.window_resizer',
                            'src.backend.capture.win32','src.backend.input.win32','src.core.device'],
             excludes=['torch','tensorflow','matplotlib','scipy','onnx','pandas','pytest','IPython',
                       'onnxruntime.transformers','onnxruntime.quantization','onnxruntime.tools',
                       'setuptools','pip'], noarchive=False)
a.binaries = [item for item in a.binaries if not Path(item[0]).name.lower().startswith('opencv_videoio_ffmpeg')]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='에픽세븐 장비관리',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False, uac_admin=False, icon='NONE')
