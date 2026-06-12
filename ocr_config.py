import shutil
from pathlib import Path


def candidate_base_dirs(base_dir):
    base_dir = Path(base_dir)
    return [
        base_dir,
        base_dir / "_internal",
        base_dir.parent,
        base_dir.parent.parent,
    ]


def candidate_tesseract_paths(base_dir):
    candidates = []
    for root in candidate_base_dirs(base_dir):
        candidates.extend(
            [
                root / "tesseract" / "tesseract.exe",
                root / "Tesseract-OCR" / "tesseract.exe",
            ]
        )

    candidates.extend(
        [
            Path("C:/Program Files/Tesseract-OCR/tesseract.exe"),
            Path("C:/Program Files (x86)/Tesseract-OCR/tesseract.exe"),
        ]
    )

    return [
        path
        for index, path in enumerate(candidates)
        if path not in candidates[:index]
    ]


def find_tesseract_command(base_dir):
    for path in candidate_tesseract_paths(base_dir):
        if path.exists():
            return str(path)

    return shutil.which("tesseract")


def find_tessdata_dir(base_dir, tesseract_command=None):
    candidates = []
    for root in candidate_base_dirs(base_dir):
        candidates.extend(
            [
                root / "tesseract" / "tessdata",
                root / "Tesseract-OCR" / "tessdata",
            ]
        )

    if tesseract_command:
        command_path = Path(tesseract_command)
        candidates.append(command_path.parent / "tessdata")

    candidates.extend(
        [
            Path("C:/Program Files/Tesseract-OCR/tessdata"),
            Path("C:/Program Files (x86)/Tesseract-OCR/tessdata"),
        ]
    )

    unique_candidates = [
        path
        for index, path in enumerate(candidates)
        if path not in candidates[:index]
    ]

    for path in unique_candidates:
        if path.exists():
            return str(path)

    return ""


def configure_pytesseract(pytesseract_module, base_dir):
    command = find_tesseract_command(base_dir)
    if not command:
        return {
            "available": False,
            "command": "",
            "tessdata": "",
            "message": (
                "Tesseract OCR 엔진을 찾지 못했습니다. "
                "프로젝트 폴더의 tesseract/tesseract.exe 위치에 OCR 엔진을 넣거나 "
                "Windows에 Tesseract OCR을 설치해주세요."
            ),
        }

    tessdata = find_tessdata_dir(base_dir, command)
    pytesseract_module.pytesseract.tesseract_cmd = command

    return {
        "available": True,
        "command": command,
        "tessdata": tessdata,
        "message": f"Tesseract OCR 엔진을 찾았습니다: {command}",
    }


def get_ocr_status(base_dir):
    command = find_tesseract_command(base_dir)
    tessdata = find_tessdata_dir(base_dir, command)
    checked_paths = [str(path) for path in candidate_tesseract_paths(base_dir)]
    checked_paths.append("PATH:tesseract")

    if command:
        message = f"Tesseract OCR 엔진을 찾았습니다: {command}"
        if tessdata:
            message += f" / tessdata: {tessdata}"
        else:
            message += " / tessdata 폴더는 찾지 못했습니다. 언어 인식이 제한될 수 있습니다."
        return {
            "available": True,
            "command": command,
            "tessdata": tessdata,
            "checked_paths": checked_paths,
            "message": message,
        }

    return {
        "available": False,
        "command": "",
        "tessdata": "",
        "checked_paths": checked_paths,
        "message": (
            "Tesseract OCR 엔진을 찾지 못했습니다. 이미지 자동 분석을 사용하려면 "
            "프로젝트의 tesseract/tesseract.exe 위치에 OCR 엔진을 넣어주세요."
        ),
    }
