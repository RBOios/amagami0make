#!/usr/bin/env python3
"""Apply Amagami iOS shell patches to a krkrsdl2 checkout.

Usage: apply_engine_patches.py <engine_dir> <repo_dir>
Each replacement must match exactly once or the script fails.
"""
import shutil
import sys
from pathlib import Path


def replace_once(path: Path, old: str, new: str, what: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"patch failed ({what}): {count} matches in {path}")
    path.write_text(text.replace(old, new), encoding="utf-8")
    print(f"patched {what}")


def main() -> None:
    engine = Path(sys.argv[1])
    repo = Path(sys.argv[2])

    # 1. Shell entry point: resolve game folder before engine arg parsing.
    entry = engine / "src/core/sdl2/SDLEntrypoint.cpp"
    replace_once(
        entry,
        '#include "SDLApplication.h"\n#include "SysInitImpl.h"',
        '#include "SDLApplication.h"\n#include "SysInitImpl.h"\n'
        '#if defined(__APPLE__)\n#include "AmagamiShell.h"\n#endif',
        "entrypoint include",
    )
    replace_once(
        entry,
        "\t\tkrkrsdl2_pre_init_platform();\n",
        "\t\tkrkrsdl2_pre_init_platform();\n"
        "#if defined(__APPLE__)\n"
        "\t\tif (AmagamiShellPrepare(&argc, &argv)) return 2;\n"
        "#endif\n",
        "entrypoint shell call",
    )

    # 2. exePath points at the sandbox project folder (symlinks + overlay),
    #    so archive registration and loose-file priority match Windows.
    storage = engine / "src/core/base/sdl2/StorageImpl.cpp"
    replace_once(
        storage,
        "ttstr TVPGetAppPath()\n{\n"
        "\tstatic ttstr exepath(TVPExtractStoragePath(TVPNormalizeStorageName(ExePath())));\n"
        "\treturn exepath;\n}",
        "ttstr TVPGetAppPath()\n{\n"
        "\tconst char *project = SDL_getenv(\"AMAGAMI_PROJECT_PATH\");\n"
        "\tif (project && project[0])\n"
        "\t{\n"
        "\t\tstatic ttstr projectpath = []() {\n"
        "\t\t\tttstr p(TVPNormalizeStorageName(ttstr(SDL_getenv(\"AMAGAMI_PROJECT_PATH\")) + TJS_W(\"/\")));\n"
        "\t\t\tif (p.GetLastChar() != TJS_W('/')) p += TJS_W(\"/\");\n"
        "\t\t\treturn p;\n"
        "\t\t}();\n"
        "\t\treturn projectpath;\n"
        "\t}\n"
        "\tstatic ttstr exepath(TVPExtractStoragePath(TVPNormalizeStorageName(ExePath())));\n"
        "\treturn exepath;\n}",
        "TVPGetAppPath project path",
    )

    # 3. Copy shell sources into the engine tree and add them to the target.
    shell_dst = engine / "ios-shell"
    if shell_dst.exists():
        shutil.rmtree(shell_dst)
    shutil.copytree(repo / "ios-shell", shell_dst)
    cmake = engine / "CMakeLists.txt"
    with cmake.open("a", encoding="utf-8") as f:
        f.write(
            "\n# Amagami iOS shell\n"
            "if(IOS)\n"
            "    target_sources(krkrsdl2 PRIVATE ios-shell/AmagamiShell.mm)\n"
            "    target_include_directories(krkrsdl2 PRIVATE ios-shell)\n"
            "    target_link_libraries(krkrsdl2 z "
            "\"-framework UniformTypeIdentifiers\")\n"
            "endif()\n"
        )
    print("patched CMakeLists shell sources")

    # 4. Bundle identity (appears in both iOS and macOS property blocks).
    text = cmake.read_text(encoding="utf-8")
    if text.count("pw.uyjulian.krkrsdl2") < 1:
        raise SystemExit("patch failed (bundle id): not found")
    text = text.replace("pw.uyjulian.krkrsdl2", "com.rboios.amagami0make")
    text = text.replace('MACOSX_BUNDLE_BUNDLE_NAME "Kirikiri SDL2"',
                        'MACOSX_BUNDLE_BUNDLE_NAME "Amagami0make"')
    cmake.write_text(text, encoding="utf-8")
    print("patched bundle identity")

    # 5. File sharing so shell.log is visible in the Files app.
    plist = engine / "src/config/iOSBundleInfo.plist.in"
    replace_once(
        plist,
        "\t<key>UIRequiresFullScreen</key>",
        "\t<key>UIFileSharingEnabled</key>\n\t<true/>\n"
        "\t<key>LSSupportsOpeningDocumentsInPlace</key>\n\t<true/>\n"
        "\t<key>UIRequiresFullScreen</key>",
        "Info.plist file sharing",
    )

    # 6. App icon.
    icon_src = repo / "ios-shell/AppIcon.appiconset"
    icon_dst = (engine / "src/resources/ios/Images.xcassets"
                / "AppIcon.appiconset")
    if icon_src.exists() and icon_dst.exists():
        for item in icon_src.iterdir():
            shutil.copy(item, icon_dst / item.name)
        print("patched app icon")

    print("all engine patches applied")


if __name__ == "__main__":
    main()
