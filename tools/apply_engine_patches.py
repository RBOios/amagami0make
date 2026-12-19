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
    if old not in text and new in text:
        print(f"already patched {what}")
        return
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
    if "# Amagami iOS shell" in cmake.read_text(encoding="utf-8"):
        print("already patched CMakeLists shell sources")
    else:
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
    text = cmake.read_text(encoding="utf-8")
    if "AVFoundation" not in text:
        with cmake.open("a", encoding="utf-8") as f:
            f.write("\nif(IOS)\n    target_link_libraries(krkrsdl2 \"-framework AVFoundation\")\nendif()\n")
        print("patched CMakeLists AVFoundation")

    # 4. Bundle identity (appears in both iOS and macOS property blocks).
    text = cmake.read_text(encoding="utf-8")
    if (text.count("pw.uyjulian.krkrsdl2") < 1
            and "com.rboios.amagami0make" not in text
            and "com.amagami0make" not in text):
        raise SystemExit("patch failed (bundle id): not found")
    text = text.replace("pw.uyjulian.krkrsdl2", "com.amagami0make")
    text = text.replace("com.rboios.amagami0make", "com.amagami0make")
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

    replace_once(
        plist,
        "\t<key>NSBluetoothPeripheralUsageDescription</key>",
        "\t<key>UISupportedInterfaceOrientations</key>\n"
        "\t<array>\n"
        "\t\t<string>UIInterfaceOrientationLandscapeLeft</string>\n"
        "\t\t<string>UIInterfaceOrientationLandscapeRight</string>\n"
        "\t</array>\n"
        "\t<key>UISupportedInterfaceOrientations~ipad</key>\n"
        "\t<array>\n"
        "\t\t<string>UIInterfaceOrientationLandscapeLeft</string>\n"
        "\t\t<string>UIInterfaceOrientationLandscapeRight</string>\n"
        "\t</array>\n"
        "\t<key>NSBluetoothPeripheralUsageDescription</key>",
        "Info.plist landscape only",
    )

    # Entrypoint diagnostics: log stages and exception type.
    replace_once(
        entry,
        '#include "SysInitImpl.h"',
        '#include "SysInitImpl.h"\n#include <cstdio>\n#include <exception>',
        "entrypoint diagnostics include",
    )
    replace_once(
        entry,
        "\t\tif (krkrsdl2_init_platform())",
        '\t\tfprintf(stderr, "[engine] init_platform\\n");\n'
        "\t\tif (krkrsdl2_init_platform())",
        "entrypoint init log",
    )
    replace_once(
        entry,
        "\t\tkrkrsdl2_run_main_loop();",
        '\t\tfprintf(stderr, "[engine] run_main_loop\\n");\n'
        "\t\tkrkrsdl2_run_main_loop();\n"
        '\t\tfprintf(stderr, "[engine] main loop ended\\n");',
        "entrypoint loop log",
    )
    replace_once(
        entry,
        "\tcatch (...)\n\t{\n\t\tTVPTerminateCode = 2;",
        "\tcatch (const std::exception &e)\n\t{\n"
        '\t\tfprintf(stderr, "[engine] std::exception: %s\\n", e.what());\n'
        "\t\tTVPTerminateCode = 2;\n\t\treturn TVPTerminateCode;\n\t}\n"
        "\tcatch (...)\n\t{\n"
        '\t\tfprintf(stderr, "[engine] unknown exception\\n");\n'
        "\t\tTVPTerminateCode = 2;",
        "entrypoint exception log",
    )

    # iOS exit: SDL_main runs inside UIApplicationMain, so returning from it
    # leaves the app alive on a black screen after the game quits (main loop
    # ended, window closed). Exit the process explicitly once cleanup is done.
    # This is a sideloaded game shell, not an App Store app, so exit() here is
    # the intended "game over" behaviour, matching TVPTerminateSync.
    replace_once(
        entry,
        "#include <exception>\n#if defined(__APPLE__)\n#include \"AmagamiShell.h\"",
        "#include <exception>\n#include <cstdlib>\n#if defined(__APPLE__)\n#include \"AmagamiShell.h\"",
        "entrypoint cstdlib include",
    )
    replace_once(
        entry,
        "\t\tkrkrsdl2_cleanup();\n#endif\n\t}\n\tcatch (const std::exception &e)",
        "\t\tkrkrsdl2_cleanup();\n#endif\n"
        "#if defined(__APPLE__)\n"
        '\t\tfprintf(stderr, "[engine] exiting process\\n");\n'
        "\t\tfflush(stderr);\n"
        "\t\texit(TVPTerminateCode);\n"
        "#endif\n"
        "\t}\n\tcatch (const std::exception &e)",
        "entrypoint exit after main loop",
    )

    # Application exception diagnostics.
    app_cpp = engine / "src/core/environ/sdl2/Application.cpp"
    replace_once(
        app_cpp,
        '#include <assert.h>',
        '#include <assert.h>\n#include <cstdio>',
        "application diagnostics include",
    )
    replace_once(
        app_cpp,
        "\t} catch( const Exception &exception ) {",
        "\t} catch( const Exception &exception ) {\n"
        '\t\tfprintf(stderr, "[engine] Exception: %s\\n", ttstr(exception.what()).AsNarrowStdString().c_str());',
        "application Exception log",
    )
    replace_once(
        app_cpp,
        "\t} catch( const TJS::eTJSScriptError &e ) {",
        "\t} catch( const TJS::eTJSScriptError &e ) {\n"
        '\t\tfprintf(stderr, "[engine] eTJSScriptError: %s\\n", e.GetMessage().AsNarrowStdString().c_str());',
        "application script error log",
    )
    replace_once(
        app_cpp,
        "\t} catch( const TJS::eTJS &e) {",
        "\t} catch( const TJS::eTJS &e) {\n"
        '\t\tfprintf(stderr, "[engine] eTJS: %s\\n", e.GetMessage().AsNarrowStdString().c_str());',
        "application eTJS log",
    )
    replace_once(
        app_cpp,
        "\t} catch( const std::exception &e ) {\n\t\tShowException( ttstr(e.what()).c_str() );",
        "\t} catch( const std::exception &e ) {\n"
        '\t\tfprintf(stderr, "[engine] std::exception: %s\\n", e.what());\n'
        "\t\tShowException( ttstr(e.what()).c_str() );",
        "application std exception log",
    )
    replace_once(
        app_cpp,
        "\t\tif(TVPProjectDirSelected) TVPInitializeStartupScript();",
        '\t\tfprintf(stderr, "[engine] project selected=%d, startup script\\n", (int)TVPProjectDirSelected);\n'
        "\t\tif(TVPProjectDirSelected) TVPInitializeStartupScript();\n"
        '\t\tfprintf(stderr, "[engine] startup script done\\n");',
        "application startup log",
    )
    # Engine console log -> stderr (lands in Documents/engine.log).
    # Script errors at startup (e.g. "Script exception raised" + trace) are only
    # written to the engine's internal log, and the app then terminates, so
    # without this the reason for an instant quit is invisible.
    debug_cpp = engine / "external/krkrz/utils/DebugIntf.cpp"
    replace_once(
        debug_cpp,
        "#include <time.h>\n#include \"DebugIntf.h\"",
        "#include <time.h>\n#include <cstdio>\n#include <string>\n#include \"DebugIntf.h\"",
        "debug log include",
    )
    replace_once(
        debug_cpp,
        "\tif(TVPOnLog) TVPOnLog(buf);\n",
        "\tif(TVPOnLog) TVPOnLog(buf);\n"
        "\t{\n"
        "\t\tstd::string _u8;\n"
        "\t\tfor(const tjs_char *_c = buf.c_str(); *_c; ++_c)\n"
        "\t\t{\n"
        "\t\t\tunsigned long _cp = (unsigned long)(*_c);\n"
        "\t\t\tif(sizeof(tjs_char) == 2 && _cp >= 0xD800 && _cp <= 0xDBFF &&\n"
        "\t\t\t\t(unsigned long)_c[1] >= 0xDC00 && (unsigned long)_c[1] <= 0xDFFF)\n"
        "\t\t\t{ _cp = 0x10000 + ((_cp - 0xD800) << 10) + ((unsigned long)_c[1] - 0xDC00); ++_c; }\n"
        "\t\t\tif(_cp < 0x80) _u8 += (char)_cp;\n"
        "\t\t\telse if(_cp < 0x800) { _u8 += (char)(0xC0 | (_cp >> 6)); _u8 += (char)(0x80 | (_cp & 0x3F)); }\n"
        "\t\t\telse if(_cp < 0x10000) { _u8 += (char)(0xE0 | (_cp >> 12)); _u8 += (char)(0x80 | ((_cp >> 6) & 0x3F)); _u8 += (char)(0x80 | (_cp & 0x3F)); }\n"
        "\t\t\telse { _u8 += (char)(0xF0 | (_cp >> 18)); _u8 += (char)(0x80 | ((_cp >> 12) & 0x3F)); _u8 += (char)(0x80 | ((_cp >> 6) & 0x3F)); _u8 += (char)(0x80 | (_cp & 0x3F)); }\n"
        "\t\t}\n"
        "\t\tfprintf(stderr, \"[krkr] %s\\n\", _u8.c_str());\n"
        "\t}\n",
        "log mirror to stderr",
    )

    # Also log message boxes and termination: System.inform()+System.exit()
    # (e.g. a failed startup check) quits without any exception or log line,
    # and the SDL message box cannot be shown before a window exists.
    app_h = engine / "src/core/environ/sdl2/Application.h"
    replace_once(
        app_h,
        "#include <SDL.h>",
        "#include <SDL.h>\n#include <cstdio>",
        "application.h stdio include",
    )
    replace_once(
        app_h,
        "\t\t\treturn SDL_ShowSimpleMessageBox(type, c_utf8.c_str(), s_utf8.c_str(), nullptr);",
        '\t\t\tfprintf(stderr, "[engine] MessageDlg [%s]: %s\\n", c_utf8.c_str(), s_utf8.c_str());\n'
        "\t\t\treturn SDL_ShowSimpleMessageBox(type, c_utf8.c_str(), s_utf8.c_str(), nullptr);",
        "message dialog log",
    )
    replace_once(
        app_cpp,
        "void tTVPApplication::Terminate() {\n",
        "void tTVPApplication::Terminate() {\n"
        '\tfprintf(stderr, "[engine] Application::Terminate\\n");\n',
        "terminate log",
    )


    # Upstream bug: the bundle search sets an empty project dir and marks it
    # selected when nothing was found, so the positional project folder the
    # shell passes is ignored and startup.tjs cannot be found.
    sys_init = engine / "src/core/base/sdl2/SysInitImpl.cpp"
    replace_once(
        sys_init,
        "\t\tif (!found_dir.length())\n"
        "\t\t{\n"
        "\t\t\tTVPProjectDir = TVPNormalizeStorageName(found_dir);",
        "\t\tif (found_dir.length())\n"
        "\t\t{\n"
        "\t\t\tTVPProjectDir = TVPNormalizeStorageName(found_dir);",
        "project dir found check",
    )


    # KAG 3.26 sets Window.innerSunken, which krkrsdl2 only registers under
    # USE_OBSOLETE_FUNCTIONS. Register those obsolete window properties.
    window_intf = engine / "external/krkrz/visual/WindowIntf.cpp"
    replace_once(
        window_intf,
        "#ifdef USE_OBSOLETE_FUNCTIONS\nTJS_BEGIN_NATIVE_PROP_DECL(layerLeft)",
        "TJS_BEGIN_NATIVE_PROP_DECL(layerLeft)",
        "obsolete window properties guard",
    )
    replace_once(
        window_intf,
        "TJS_END_NATIVE_PROP_DECL(innerSunken)\n#endif",
        "TJS_END_NATIVE_PROP_DECL(innerSunken)",
        "obsolete window properties endif",
    )


    # KAGParser was split out of Kirikiri Z into a plugin; KAG 3.26 needs it.
    # Vendor the official kagparser sources and register the class statically.
    kag_src = repo / "ios-shell/kagparser"
    kag_dst = engine / "src/plugins/kagparser"
    kag_dst.mkdir(parents=True, exist_ok=True)
    for name in ("KAGParser.cpp", "KAGParser.h", "tjsHashSearch.h"):
        shutil.copyfile(kag_src / name, kag_dst / name)
    script_mgn = engine / "external/krkrz/base/ScriptMgnIntf.cpp"
    replace_once(
        script_mgn,
        "REGISTER_OBJECT(VideoOverlay, TVPCreateNativeClass_VideoOverlay());",
        "REGISTER_OBJECT(VideoOverlay, TVPCreateNativeClass_VideoOverlay());\n"
        "\textern iTJSDispatch2 * TVPCreateNativeClass_KAGParser();\n"
        "\tREGISTER_OBJECT(KAGParser, TVPCreateNativeClass_KAGParser());",
        "KAGParser registration",
    )


    cmake_text = cmake.read_text(encoding="utf-8")
    if "kagparser/KAGParser.cpp" not in cmake_text:
        with cmake.open("a", encoding="utf-8") as f:
            f.write(
                "\n# KAGParser (static)\n"
                "target_sources(krkrsdl2 PRIVATE src/plugins/kagparser/KAGParser.cpp)\n"
                "target_include_directories(krkrsdl2 PRIVATE src/plugins src/plugins/kagparser)\n"
                "set_source_files_properties(src/plugins/kagparser/KAGParser.cpp PROPERTIES SKIP_PRECOMPILE_HEADERS ON)\n"
            )
        print("patched CMakeLists kagparser sources")


    if "SKIP_PRECOMPILE_HEADERS" not in cmake_text:
        with cmake.open("a", encoding="utf-8") as f:
            f.write("set_source_files_properties(src/plugins/kagparser/KAGParser.cpp PROPERTIES SKIP_PRECOMPILE_HEADERS ON)\n")

    # Ogg Vorbis: wuvorbis.dll cannot load on iOS, so register a static
    # stb_vorbis based TSS decoder instead ([loadplugin] stays a no-op).
    vorbis_src = repo / "ios-shell/vorbis"
    vorbis_dst = engine / "src/plugins/vorbis"
    vorbis_dst.mkdir(parents=True, exist_ok=True)
    for name in ("AmagamiVorbisDecoder.cpp", "AmagamiVorbisDecoder.h",
                 "stb_vorbis.h"):
        shutil.copyfile(vorbis_src / name, vorbis_dst / name)
    wave_impl = engine / "src/core/sound/sdl2/WaveImpl.cpp"
    replace_once(
        wave_impl,
        "\t\tTVPRegisterWaveDecoderCreator(&TVPTSSWaveDecoderCreator);\n"
        "\t\tTVPTSSWaveDecoderCreatorRegistered = true;",
        "\t\tTVPRegisterWaveDecoderCreator(&TVPTSSWaveDecoderCreator);\n"
        "\t\textern void AmagamiRegisterVorbisDecoder();\n"
        "\t\tAmagamiRegisterVorbisDecoder();\n"
        "\t\tTVPTSSWaveDecoderCreatorRegistered = true;",
        "vorbis decoder registration",
    )
    cmake_text = cmake.read_text(encoding="utf-8")
    if "vorbis/AmagamiVorbisDecoder.cpp" not in cmake_text:
        with cmake.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Ogg Vorbis decoder (static)\n"
                "target_sources(krkrsdl2 PRIVATE src/plugins/vorbis/AmagamiVorbisDecoder.cpp)\n"
                "target_include_directories(krkrsdl2 PRIVATE src/plugins/vorbis)\n"
                "set_source_files_properties(src/plugins/vorbis/AmagamiVorbisDecoder.cpp PROPERTIES SKIP_PRECOMPILE_HEADERS ON)\n"
            )
        print("patched CMakeLists vorbis sources")

    # 6. App icon.
    icon_src = repo / "ios-shell/AppIcon.appiconset"
    icon_dst = (engine / "src/resources/ios/Images.xcassets"
                / "AppIcon.appiconset")
    if icon_src.exists() and icon_dst.exists():
        for item in icon_src.iterdir():
            shutil.copy(item, icon_dst / item.name)
        print("patched app icon")

    # 6b. Launcher background image.
    bg_src = repo / "ios-shell/LauncherBackground.imageset"
    bg_dst = (engine / "src/resources/ios/Images.xcassets"
              / "LauncherBackground.imageset")
    if bg_src.exists():
        bg_dst.mkdir(parents=True, exist_ok=True)
        for item in bg_src.iterdir():
            shutil.copy(item, bg_dst / item.name)
        print("patched launcher background")

    # 6c. Launch storyboard. Without UILaunchStoryboardName iOS treats
    #     the app as a legacy portrait app: it launches portrait even
    #     though UISupportedInterfaceOrientations is landscape-only,
    #     then visibly rotates once the launcher window appears, and
    #     taps during that rotation are swallowed. A (black) launch
    #     storyboard makes the system start in landscape directly.
    #     The file itself rides along with the ios-shell copytree in
    #     section 3; here it only needs to join the target resources
    #     and be named in Info.plist.
    cmake_text = cmake.read_text(encoding="utf-8")
    if "# Amagami launch storyboard" in cmake_text:
        print("already patched CMakeLists launch storyboard")
    else:
        with cmake.open("a", encoding="utf-8") as f:
            f.write(
                "\n# Amagami launch storyboard\n"
                "if(IOS)\n"
                "    target_sources(krkrsdl2 PRIVATE "
                "ios-shell/LaunchScreen.storyboard)\n"
                "    set_property(SOURCE "
                "ios-shell/LaunchScreen.storyboard PROPERTY "
                "MACOSX_PACKAGE_LOCATION \"Resources\")\n"
                "endif()\n"
            )
        print("patched CMakeLists launch storyboard")
    if "<key>UILaunchStoryboardName</key>" in plist.read_text(
            encoding="utf-8"):
        print("already patched Info.plist launch storyboard")
    else:
        replace_once(
            plist,
            "\t<key>UIRequiresFullScreen</key>",
            "\t<key>UILaunchStoryboardName</key>\n"
            "\t<string>LaunchScreen</string>\n"
            "\t<key>UIRequiresFullScreen</key>",
            "Info.plist launch storyboard",
        )

    # 7. Tolerate auto paths without a trailing delimiter.
    storage_intf = engine / "external/krkrz/base/StorageIntf.cpp"
    replace_once(
        storage_intf,
        "void TVPAddAutoPath(const ttstr & name)\n{\n"
        "\ttTJSCriticalSectionHolder cs_holder(TVPCreateStreamCS);\n\n"
        "\ttjs_char lastchar = name.GetLastChar();\n"
        "\tif(lastchar != TVPArchiveDelimiter && lastchar != TJS_W('/') && lastchar != TJS_W('\\\\'))\n"
        "\t\tTVPThrowExceptionMessage(TVPMissingPathDelimiterAtLast);",
        "void TVPAddAutoPath(const ttstr & _name)\n{\n"
        "\ttTJSCriticalSectionHolder cs_holder(TVPCreateStreamCS);\n\n"
        "\tttstr name(_name);\n"
        "\ttjs_char lastchar = name.GetLastChar();\n"
        "\tif(lastchar != TVPArchiveDelimiter && lastchar != TJS_W('/') && lastchar != TJS_W('\\\\'))\n"
        "\t\tname += TJS_W(\"/\");",
        "TVPAddAutoPath delimiter tolerance",
    )

    replace_once(
        storage_intf,
        "void TVPRemoveAutoPath(const ttstr &name)\n{\n"
        "\ttTJSCriticalSectionHolder cs_holder(TVPCreateStreamCS);\n\n"
        "\ttjs_char lastchar = name.GetLastChar();\n"
        "\tif(lastchar != TVPArchiveDelimiter && lastchar != TJS_W('/') && lastchar != TJS_W('\\\\'))\n"
        "\t\tTVPThrowExceptionMessage(TVPMissingPathDelimiterAtLast);",
        "void TVPRemoveAutoPath(const ttstr &_name)\n{\n"
        "\ttTJSCriticalSectionHolder cs_holder(TVPCreateStreamCS);\n\n"
        "\tttstr name(_name);\n"
        "\ttjs_char lastchar = name.GetLastChar();\n"
        "\tif(lastchar != TVPArchiveDelimiter && lastchar != TJS_W('/') && lastchar != TJS_W('\\\\'))\n"
        "\t\tname += TJS_W(\"/\");",
        "TVPRemoveAutoPath delimiter tolerance",
    )
    replace_once(
        storage_intf,
        "void tTVPStorageMediaManager::SetCurrentDirectory(const ttstr &name)\n{\n"
        "\ttjs_char ch = name.GetLastChar();\n"
        "\tif(ch != TJS_W('/') && ch != TJS_W('\\\\') && ch != TVPArchiveDelimiter)\n"
        "\t\tTVPThrowExceptionMessage(TVPMissingPathDelimiterAtLast);",
        "void tTVPStorageMediaManager::SetCurrentDirectory(const ttstr &_name)\n{\n"
        "\tttstr name(_name);\n"
        "\ttjs_char ch = name.GetLastChar();\n"
        "\tif(ch != TJS_W('/') && ch != TJS_W('\\\\') && ch != TVPArchiveDelimiter)\n"
        "\t\tname += TJS_W(\"/\");",
        "SetCurrentDirectory delimiter tolerance",
    )


    # 8. Two-finger tap -> right click (game rclick menu). The first
    #    finger also generates a synthetic left mouse event via
    #    SDL_HINT_TOUCH_MOUSE_EVENTS; when a second finger lands, post a
    #    right down/up and swallow the pending left-button up so the tap
    #    does not also advance dialogue / click a button.
    sdl_app = engine / "src/core/sdl2/SDLApplication.cpp"
    replace_once(
        sdl_app,
        "bool TVPWindowWindow::window_receive_event_input(SDL_Event event)\n{\n"
        "\tif (this->isBeingDeleted)",
        "static int amagamiFingerCount = 0;\n"
        "static bool amagamiSuppressLeftUp = false;\n\n"
        "bool TVPWindowWindow::window_receive_event_input(SDL_Event event)\n{\n"
        "\t// amagami two-finger right click state above\n"
        "\tif (this->isBeingDeleted)",
        "two-finger state",
    )
    replace_once(
        sdl_app,
        "\t\t\t\tcase SDL_MOUSEBUTTONDOWN:\n"
        "\t\t\t\tcase SDL_MOUSEBUTTONUP:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tif (SDL_IsTextInputActive() && this->imeCompositionStr)",
        "\t\t\t\tcase SDL_MOUSEBUTTONDOWN:\n"
        "\t\t\t\tcase SDL_MOUSEBUTTONUP:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tif (event.type == SDL_MOUSEBUTTONUP && amagamiSuppressLeftUp &&\n"
        "\t\t\t\t\t\tevent.button.button == SDL_BUTTON_LEFT)\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\tamagamiSuppressLeftUp = false;\n"
        "\t\t\t\t\t\treturn true;\n"
        "\t\t\t\t\t}\n"
        "\t\t\t\t\tif (SDL_IsTextInputActive() && this->imeCompositionStr)",
        "two-finger suppress left up",
    )
    if "amagamiFingerCount == 2" in sdl_app.read_text(encoding="utf-8"):
        print("already patched two-finger right click")
    else:
        replace_once(
            sdl_app,
            "\t\t\t\tcase SDL_FINGERDOWN:\n"
            "\t\t\t\tcase SDL_FINGERUP:\n"
            "\t\t\t\t{\n"
            "\t\t\t\t\tswitch (event.tfinger.type)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tcase SDL_FINGERDOWN:",
            "\t\t\t\tcase SDL_FINGERDOWN:\n"
            "\t\t\t\tcase SDL_FINGERUP:\n"
            "\t\t\t\t{\n"
            "\t\t\t\t\tif (event.type == SDL_FINGERDOWN)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tamagamiFingerCount++;\n"
            "\t\t\t\t\t\tif (amagamiFingerCount == 2)\n"
            "\t\t\t\t\t\t{\n"
            "\t\t\t\t\t\t\tamagamiSuppressLeftUp = true;\n"
            "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s));\n"
            "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s));\n"
            "\t\t\t\t\t\t}\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\telse if (amagamiFingerCount > 0)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tamagamiFingerCount--;\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\tswitch (event.tfinger.type)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tcase SDL_FINGERDOWN:",
            "two-finger right click",
        )
    # KAG's onPrimaryRightClick checks getKeyState(VK_LBUTTON): with the
    # first finger still down, SDL reports the synthetic left button as
    # held, so the game enters auto mode instead of opening the rclick
    # menu. Hide the left button while a two-finger tap is in flight,
    # and strip ssLeft from the synthesized right-click shift state.
    replace_once(
        sdl_app,
        "\t\t\t\t\t\t\tamagamiSuppressLeftUp = true;\n"
        "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s));\n"
        "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s));",
        "\t\t\t\t\t\t\tamagamiSuppressLeftUp = true;\n"
        "\t\t\t\t\t\t\tTVPAddLog(ttstr(\"amagami two-finger right click\"));\n"
        "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
        "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));",
        "two-finger right click shift state",
    )
    replace_once(
        sdl_app,
        "bool TVPGetKeyMouseAsyncState(tjs_uint keycode, bool getcurrent)\n"
        "{\n"
        "\tif (keycode >= VK_LBUTTON && keycode <= VK_XBUTTON2 && keycode != VK_CANCEL)",
        "bool TVPGetKeyMouseAsyncState(tjs_uint keycode, bool getcurrent)\n"
        "{\n"
        "\tif (keycode == VK_LBUTTON && amagamiSuppressLeftUp)\n"
        "\t{\n"
        "\t\treturn false;\n"
        "\t}\n"
        "\tif (keycode >= VK_LBUTTON && keycode <= VK_XBUTTON2 && keycode != VK_CANCEL)",
        "two-finger hide left button state",
    )


    # 9. No fill/stretch mode: the game screen stays at the original
    #    4:3 letterbox. (Cached engines patched by older builds still
    #    contain the fill code, but it is gated on AMAGAMI_FILL_MODE,
    #    which the shell no longer sets and explicitly unsets.)
    # Initial orientation hint so the app starts landscape where possible.
    if "<key>UIInterfaceOrientation</key>" in plist.read_text(encoding="utf-8"):
        print("already patched Info.plist initial orientation")
    else:
        replace_once(
                plist,
                "\t<key>UISupportedInterfaceOrientations</key>",
                "\t<key>UIInterfaceOrientation</key>\n"
                "\t<string>UIInterfaceOrientationLandscapeRight</string>\n"
                "\t<key>UISupportedInterfaceOrientations</key>",
                "Info.plist initial orientation",
            )

    print("all engine patches applied")


if __name__ == "__main__":
    main()
