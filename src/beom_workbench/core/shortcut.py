"""데스크톱 앱 바로가기 — 시작 메뉴(검색에 나옴)·바탕화면에서 앱을 열 수 있게.

Windows 는 기본 제공 WScript.Shell 로 .lnk 를 만든다 (추가 설치 없음). Linux 는 ~/.local/share/applications 의 .desktop.
macOS 는 ~/Applications/beom-workbench.app — Finder·Launchpad·Spotlight 에서 열리고, Dock·메뉴 막대에 'Python' 대신 이름이 보인다.
아이콘(.ico/.png)은 앱이 그려서 툴킷 홈에 둔다 (app/main.py: write_icon_files).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from beom_workbench.common.response import ToolError
from beom_workbench.config import Settings

NAME = "beom-workbench"   # 바로가기 이름
EXE = "beom-workbench-app"  # 앱 실행 파일 (gui-script) — 명령줄 도구 beom-workbench 와 다른 이름
LOCATIONS = ("start", "desktop")


def app_exe() -> Path | None:
    """앱 실행 파일 — 같은 환경(venv·pipx)의 gui-script."""
    here = Path(sys.executable).parent
    for cand in (here / f"{EXE}.exe", here / "Scripts" / f"{EXE}.exe", here / EXE):
        if cand.is_file():
            return cand
    found = shutil.which(EXE)
    return Path(found) if found else None


def _windows_dir(which: str) -> Path:
    if which == "start":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    return _desktop()


def _desktop() -> Path:
    """실제 바탕화면 — OneDrive 로 옮겨진 경우(OneDrive 안의 바탕 화면)도 Windows 에 직접 묻는다.
    PowerShell 출력은 콘솔 코드 페이지(cp949·UTF-8)에 따라 한글이 깨질 수 있어 쓰지 않는다."""
    import ctypes
    from ctypes import wintypes

    buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    try:  # CSIDL_DESKTOPDIRECTORY = 0x10
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except (AttributeError, OSError):
        pass
    return Path.home() / "Desktop"


def paths() -> dict[str, Path]:
    if sys.platform == "win32":
        return {w: _windows_dir(w) / f"{NAME}.lnk" for w in LOCATIONS}
    if sys.platform.startswith("linux"):
        return {"start": Path.home() / ".local" / "share" / "applications" / f"{NAME}.desktop",
                "desktop": Path.home() / "Desktop" / f"{NAME}.desktop"}
    if sys.platform == "darwin":  # macOS 는 앱 하나 — 바탕화면 바로가기는 쓰지 않는다 (Dock 에 끌어 두면 된다)
        return {"start": Path.home() / "Applications" / f"{NAME}.app"}
    return {}


def _there(p: Path) -> bool:
    return p.is_file() or (p / "Contents" / "Info.plist").is_file()


def status() -> dict:
    return {"supported": bool(paths()), "exe": str(app_exe() or ""),
            "installed": {w: _there(p) for w, p in paths().items()}}


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def create(settings: Settings, where: tuple[str, ...] = LOCATIONS, icon: Path | None = None) -> dict:
    exe = app_exe()
    if exe is None:
        raise ToolError("not_found", f"앱 실행 파일({EXE})을 찾지 못함", recovery='pip install "beom-workbench[app]" 로 앱 구성요소를 설치')
    made = {}
    for w in where:
        dst = paths().get(w)
        if dst is None and sys.platform == "darwin":
            continue  # macOS 에는 앱 하나만 (바탕화면 바로가기 없음)
        if dst is None:
            raise ToolError("capability_unavailable", "이 운영체제에서는 바로가기를 만들 수 없음")
        if sys.platform == "darwin":
            _mac_app(dst, exe, icon)
            made[w] = str(dst)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            # 경로는 환경 변수로 넘긴다 — 스크립트 글자에 넣으면 경로 속 따옴표(’ 등)가 명령으로 읽힐 수 있다
            env = dict(os.environ, BEOM_LNK=str(dst), BEOM_EXE=str(exe), BEOM_HOME=str(settings.home),
                       BEOM_ICON=(str(icon) + ",0") if icon and icon.is_file() else "")
            script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:BEOM_LNK); "
                      "$s.TargetPath = $env:BEOM_EXE; $s.WorkingDirectory = $env:BEOM_HOME; "
                      "$s.Description = 'beom-workbench'; if ($env:BEOM_ICON) { $s.IconLocation = $env:BEOM_ICON }; $s.Save()")
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env)
            if proc.returncode != 0 or not dst.is_file():
                raise ToolError("internal", f"바로가기를 만들지 못함: {(proc.stderr or proc.stdout).strip()[-300:]}")
        else:
            dst.write_text("[Desktop Entry]\nType=Application\nName=beom-workbench\nComment=에이전트 작업대 — 기획·만들기·검증\n"
                           f"Exec={exe}\n" + (f"Icon={icon}\n" if icon and icon.is_file() else "") + "Terminal=false\nCategories=Development;\n",
                           encoding="utf-8")
            dst.chmod(0o755)
        made[w] = str(dst)
    return {"created": made, "exe": str(exe)}


def _mac_app(dst: Path, exe: Path, icon: Path | None) -> None:
    """작은 .app 꾸러미 — 실행하면 같은 환경의 앱 실행 파일을 띄운다. 아이콘은 PNG 를 sips 로 .icns 로 바꿔 넣는다(실패하면 기본 아이콘)."""
    import plistlib
    if dst.exists():
        shutil.rmtree(dst)
    macos, res = dst / "Contents" / "MacOS", dst / "Contents" / "Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    launcher = macos / NAME
    launcher.write_text("#!/bin/sh\n# beom-workbench — Finder 에서 연 앱은 PATH 가 짧다. 앱이 시작할 때 로그인 셸의 PATH 를 합친다\n"
                        f"exec \"{exe}\" \"$@\"\n", encoding="utf-8", newline="\n")
    launcher.chmod(0o755)
    info = {"CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleIdentifier": "beom.workbench.app",
            "CFBundleExecutable": NAME, "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0",
            "LSMinimumSystemVersion": "11.0", "NSHighResolutionCapable": True,
            "LSArchitecturePriority": _mac_archs()}
    if icon and icon.is_file():
        icns = res / "app.icns"
        try:
            if icon.suffix.lower() == ".icns":
                shutil.copy2(icon, icns)
            else:
                subprocess.run(["sips", "-s", "format", "icns", str(icon), "--out", str(icns)], capture_output=True, timeout=60)
            if icns.is_file():
                info["CFBundleIconFile"] = "app.icns"
        except (OSError, subprocess.SubprocessError):
            pass
    with (dst / "Contents" / "Info.plist").open("wb") as f:
        plistlib.dump(info, f)
    _register(dst)


def _mac_archs() -> list[str]:
    """이 Mac 의 CPU 를 먼저 — 실행 파일이 셸 스크립트라 macOS 가 CPU 종류를 알 수 없으면 Intel 앱으로 보고 Rosetta 를
    요구한다. Rosetta 가 없는 Apple Silicon Mac 에서는 열리지 않았다 (LaunchServices -10669)."""
    from beom_workbench.common.arch import is_arm64
    return ["arm64", "x86_64"] if is_arm64() else ["x86_64", "arm64"]


def _register(app: Path) -> None:
    """LaunchServices 에 바뀐 꾸러미를 다시 알린다 — 앞서 본 정보(CPU 종류)를 기억하고 있으면 고친 뒤에도 그대로 거절한다."""
    lsr = Path("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister")
    if lsr.is_file():
        try:
            subprocess.run([str(lsr), "-f", str(app)], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass


def repair_mac() -> bool:
    """이 수정 전에 만든 macOS 앱 꾸러미(CPU 종류 표시 없음)를 고친다. 고쳤으면 True.
    앱을 띄울 때마다 부른다 — 꾸러미가 없거나 이미 맞으면 아무것도 하지 않는다."""
    if sys.platform != "darwin":
        return False
    import plistlib
    plist = paths()["start"] / "Contents" / "Info.plist"
    try:
        with plist.open("rb") as f:
            info = plistlib.load(f)
    except (OSError, ValueError):
        return False
    if info.get("LSArchitecturePriority") == _mac_archs():
        return False
    info["LSArchitecturePriority"] = _mac_archs()
    try:
        with plist.open("wb") as f:
            plistlib.dump(info, f)
    except OSError:
        return False
    _register(plist.parent.parent)
    return True


def remove(where: tuple[str, ...] = LOCATIONS) -> dict:
    gone = []
    for w in where:
        p = paths().get(w)
        if p and p.is_file():
            p.unlink()
            gone.append(str(p))
        elif p and p.suffix == ".app" and _there(p):
            shutil.rmtree(p)
            gone.append(str(p))
    return {"removed": gone}
