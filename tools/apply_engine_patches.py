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
    if new in text:
        # Already applied. This must be checked before looking for
        # `old`: most patches keep `old` as a substring of `new`
        # (e.g. the entrypoint shell call keeps the pre-init line),
        # so searching for `old` first re-applies the patch on every
        # cached-engine build and duplicates the insertion. That is
        # how AmagamiShellPrepare ended up called twice per launch
        # (launcher shown, start tapped, launcher shown again).
        # The one exception is a patch whose `new` already exists
        # elsewhere while `old` still needs removing (the obsolete
        # Window properties guard): there `old` is not part of `new`.
        if old in new or old not in text:
            # Collapse duplicates left by older patch-script versions
            # re-applying to the cached engine.
            count = text.count(new)
            if count > 1:
                first = text.index(new)
                head = text[:first + len(new)]
                tail = text[first + len(new):].replace(new, "")
                path.write_text(head + tail, encoding="utf-8")
                print(f"deduped {what} ({count} -> 1)")
            else:
                print(f"already patched {what}")
            return
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"patch failed ({what}): {count} matches in {path}")
    path.write_text(text.replace(old, new), encoding="utf-8")
    print(f"patched {what}")


def replace_any(path: Path, olds, new: str, what: str) -> None:
    """Replace the first matching variant (pristine or cached-engine
    form) with `new`; no-op if `new` is already present exactly once."""
    text = path.read_text(encoding="utf-8")
    if new in text:
        count = text.count(new)
        if count > 1:
            first = text.index(new)
            head = text[:first + len(new)]
            tail = text[first + len(new):].replace(new, "")
            path.write_text(head + tail, encoding="utf-8")
            print(f"deduped {what} ({count} -> 1)")
        else:
            print(f"already patched {what}")
        return
    for old in olds:
        if text.count(old) == 1:
            path.write_text(text.replace(old, new), encoding="utf-8")
            print(f"patched {what}")
            return
    raise SystemExit(f"patch failed ({what}): no variant matched in {path}")


def dedupe_consecutive(path: Path, block: str, what: str) -> None:
    """Collapse consecutive repeats of an insertion block left behind
    by older patch-script versions re-applying to the cached engine
    (the anchor+insertion text itself only occurs once, so the
    generic dedupe in replace_once cannot see these)."""
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    if block + block not in text:
        return
    while block + block in text:
        text = text.replace(block + block, block)
    path.write_text(text, encoding="utf-8")
    print(f"deduped consecutive {what}")


def dedupe_keep_first(path: Path, block: str, what: str) -> None:
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    if text.count(block) <= 1:
        return
    first = text.index(block)
    head = text[:first + len(block)]
    tail = text[first + len(block):].replace(block, "")
    path.write_text(head + tail, encoding="utf-8")
    print(f"deduped {what}")


# Hangul jamo composition helpers inserted into SDLApplication.cpp
# by patch 8k in main() below.
AMAGAMI_HANGUL_HELPERS = r'''
// Amagami: Hangul jamo composition (see patch script 8k).
// SDL's iOS keyboard path never reports marked/composing text:
// each jamo keystroke arrives as its own SDL_TEXTINPUT event, so
// typing a name inserted the jamo one by one instead of composed
// syllables. Compose compatibility/conjoining jamo here with the
// usual two-set automaton. The composition is shown as a single
// character in the edit layer and replaced in place (backspace +
// key press) as more jamo arrive, the same way the SDL_TEXTEDITING
// path below replaces an IME composition.
struct AmagamiHangulAction
{
	int kind; // 0 = key press of ch, 1 = backspace
	int ch;
};
static int amagamiHangulInitial = -1;
static int amagamiHangulMedial = -1;
static int amagamiHangulFinal = 0;
static bool amagamiHangulComposing = false;
static const int amagamiHangulInitialCodes[19] = {
	0x3131, 0x3132, 0x3134, 0x3137, 0x3138, 0x3139, 0x3141,
	0x3142, 0x3143, 0x3145, 0x3146, 0x3147, 0x3148, 0x3149,
	0x314A, 0x314B, 0x314C, 0x314D, 0x314E
};
static const int amagamiHangulFinalCodes[28] = {
	0, 0x3131, 0x3132, 0x3133, 0x3134, 0x3135, 0x3136, 0x3137,
	0x3139, 0x313A, 0x313B, 0x313C, 0x313D, 0x313E, 0x313F,
	0x3140, 0x3141, 0x3142, 0x3144, 0x3145, 0x3146, 0x3147,
	0x3148, 0x314A, 0x314B, 0x314C, 0x314D, 0x314E
};
static bool AmagamiHangulComposing()
{
	return amagamiHangulComposing;
}
static void AmagamiHangulFlush()
{
	amagamiHangulInitial = -1;
	amagamiHangulMedial = -1;
	amagamiHangulFinal = 0;
	amagamiHangulComposing = false;
}
static int AmagamiHangulShown()
{
	if (amagamiHangulInitial >= 0 && amagamiHangulMedial >= 0)
	{
		return 0xAC00 +
			(amagamiHangulInitial * 21 + amagamiHangulMedial) * 28 +
			amagamiHangulFinal;
	}
	if (amagamiHangulInitial >= 0)
	{
		return amagamiHangulInitialCodes[amagamiHangulInitial];
	}
	if (amagamiHangulMedial >= 0)
	{
		return 0x314F + amagamiHangulMedial;
	}
	return 0;
}
static int AmagamiHangulCombineMedial(int base, int add)
{
	if (base == 8 && add == 0) return 9;   // ㅗ+ㅏ=ㅘ
	if (base == 8 && add == 1) return 10;  // ㅗ+ㅐ=ㅙ
	if (base == 8 && add == 20) return 11; // ㅗ+ㅣ=ㅚ
	if (base == 13 && add == 4) return 14; // ㅜ+ㅓ=ㅝ
	if (base == 13 && add == 5) return 15; // ㅜ+ㅔ=ㅞ
	if (base == 13 && add == 20) return 16;// ㅜ+ㅣ=ㅟ
	if (base == 18 && add == 20) return 19;// ㅡ+ㅣ=ㅢ
	return -1;
}
static int AmagamiHangulBaseMedial(int medial)
{
	if (medial >= 9 && medial <= 11) return 8;
	if (medial >= 14 && medial <= 16) return 13;
	if (medial == 19) return 18;
	return -1;
}
static int AmagamiHangulCombineFinal(int base, int add)
{
	if (base == 1 && add == 19) return 3;  // ㄱ+ㅅ=ㄳ
	if (base == 4 && add == 22) return 5;  // ㄴ+ㅈ=ㄵ
	if (base == 4 && add == 27) return 6;  // ㄴ+ㅎ=ㄶ
	if (base == 8 && add == 1) return 9;   // ㄹ+ㄱ=ㄺ
	if (base == 8 && add == 16) return 10; // ㄹ+ㅁ=ㄻ
	if (base == 8 && add == 17) return 11; // ㄹ+ㅂ=ㄼ
	if (base == 8 && add == 19) return 12; // ㄹ+ㅅ=ㄽ
	if (base == 8 && add == 25) return 13; // ㄹ+ㅌ=ㄾ
	if (base == 8 && add == 26) return 14; // ㄹ+ㅍ=ㄿ
	if (base == 8 && add == 27) return 15; // ㄹ+ㅎ=ㅀ
	if (base == 17 && add == 19) return 18;// ㅂ+ㅅ=ㅄ
	return -1;
}
// Remaining final after splitting a compound final (or 0), and
// the initial that moves to the next syllable before a vowel.
static int AmagamiHangulSplitFinal(int final, int *nextInitial)
{
	static const int rest[28] = {
		0, 0, 0, 1, 0, 4, 4, 0, 0, 8, 8, 8, 8, 8, 8, 8,
		0, 0, 17, 0, 0, 0, 0, 0, 0, 0, 0, 0
	};
	static const int next[28] = {
		-1, 0, 1, 9, 2, 12, 18, 3, 5, 0, 6, 7, 9, 16, 17,
		18, 6, 7, 9, 9, 10, 11, 12, 14, 15, 16, 17, 18
	};
	*nextInitial = next[final];
	return rest[final];
}
// Feed one character. Returns the number of actions written, or
// -1 if ch is not a jamo (caller flushes and passes it through).
static int AmagamiHangulFeed(int ch, AmagamiHangulAction *out)
{
	int initial = -1;
	int medial = -1;
	int final = 0;
	if (ch >= 0x314F && ch <= 0x3163)
	{
		medial = ch - 0x314F;
	}
	else if (ch >= 0x1161 && ch <= 0x1175)
	{
		medial = ch - 0x1161;
	}
	else if (ch >= 0x1100 && ch <= 0x1112)
	{
		initial = ch - 0x1100;
	}
	else if (ch >= 0x11A8 && ch <= 0x11C2)
	{
		final = ch - 0x11A7;
	}
	else
	{
		for (int i = 0; i < 19; i++)
		{
			if (amagamiHangulInitialCodes[i] == ch)
			{
				initial = i;
			}
		}
		for (int i = 1; i < 28; i++)
		{
			if (amagamiHangulFinalCodes[i] == ch)
			{
				final = i;
			}
		}
		if (initial < 0 && final == 0)
		{
			return -1;
		}
		if (initial < 0)
		{
			// Compound final with no syllable to attach to;
			// pass it through as-is.
			return -1;
		}
	}
	int n = 0;
	if (!amagamiHangulComposing)
	{
		amagamiHangulInitial = initial;
		amagamiHangulMedial = medial;
		amagamiHangulFinal = 0;
		amagamiHangulComposing = true;
		out[n].kind = 0;
		out[n].ch = AmagamiHangulShown();
		return n + 1;
	}
	if (medial >= 0)
	{
		if (amagamiHangulFinal > 0)
		{
			int nextInitial = -1;
			int rest = AmagamiHangulSplitFinal(
				amagamiHangulFinal, &nextInitial);
			amagamiHangulFinal = rest;
			out[n].kind = 1;
			out[n].ch = 0;
			n++;
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			n++;
			amagamiHangulInitial = nextInitial;
			amagamiHangulMedial = medial;
			amagamiHangulFinal = 0;
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			return n + 1;
		}
		if (amagamiHangulMedial < 0)
		{
			amagamiHangulMedial = medial;
			out[n].kind = 1;
			out[n].ch = 0;
			n++;
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			return n + 1;
		}
		int combined = AmagamiHangulCombineMedial(
			amagamiHangulMedial, medial);
		if (combined >= 0)
		{
			amagamiHangulMedial = combined;
			out[n].kind = 1;
			out[n].ch = 0;
			n++;
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			return n + 1;
		}
		// Commit the current syllable/vowel, start a new vowel.
		amagamiHangulInitial = -1;
		amagamiHangulMedial = medial;
		amagamiHangulFinal = 0;
		out[n].kind = 0;
		out[n].ch = AmagamiHangulShown();
		return n + 1;
	}
	// Consonant.
	if (amagamiHangulInitial >= 0 && amagamiHangulMedial >= 0 &&
		amagamiHangulFinal == 0 && final > 0)
	{
		amagamiHangulFinal = final;
		out[n].kind = 1;
		out[n].ch = 0;
		n++;
		out[n].kind = 0;
		out[n].ch = AmagamiHangulShown();
		return n + 1;
	}
	if (amagamiHangulFinal > 0 && final > 0)
	{
		int combined = AmagamiHangulCombineFinal(
			amagamiHangulFinal, final);
		if (combined >= 0)
		{
			amagamiHangulFinal = combined;
			out[n].kind = 1;
			out[n].ch = 0;
			n++;
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			return n + 1;
		}
	}
	// Commit and start a new syllable with this consonant.
	amagamiHangulInitial = initial;
	amagamiHangulMedial = -1;
	amagamiHangulFinal = 0;
	out[n].kind = 0;
	out[n].ch = AmagamiHangulShown();
	return n + 1;
}
// Backspace while composing decomposes one jamo step instead of
// deleting the whole syllable. Returns 0 when not composing.
static int AmagamiHangulBackspace(AmagamiHangulAction *out)
{
	if (!amagamiHangulComposing)
	{
		return 0;
	}
	int n = 0;
	out[n].kind = 1;
	out[n].ch = 0;
	n++;
	if (amagamiHangulFinal > 0)
	{
		int nextInitial = -1;
		amagamiHangulFinal = AmagamiHangulSplitFinal(
			amagamiHangulFinal, &nextInitial);
		out[n].kind = 0;
		out[n].ch = AmagamiHangulShown();
		return n + 1;
	}
	if (amagamiHangulMedial >= 0)
	{
		int base = AmagamiHangulBaseMedial(amagamiHangulMedial);
		if (base >= 0)
		{
			amagamiHangulMedial = base;
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			return n + 1;
		}
		amagamiHangulMedial = -1;
		if (amagamiHangulInitial >= 0)
		{
			out[n].kind = 0;
			out[n].ch = AmagamiHangulShown();
			return n + 1;
		}
		AmagamiHangulFlush();
		return n;
	}
	AmagamiHangulFlush();
	return n;
}

'''


def main() -> None:
    engine = Path(sys.argv[1])
    repo = Path(sys.argv[2])

    # Clean up duplicate insertions from older patch-script versions
    # before applying anything (cached engine tree).
    _entry = engine / "src/core/sdl2/SDLEntrypoint.cpp"
    dedupe_consecutive(
        _entry,
        "#if defined(__APPLE__)\n"
        "\t\tif (AmagamiShellPrepare(&argc, &argv)) return 2;\n"
        "#endif\n",
        "entrypoint shell call")
    dedupe_consecutive(
        _entry,
        '#if defined(__APPLE__)\n#include "AmagamiShell.h"\n#endif\n',
        "entrypoint shell include")
    for _log in ('\t\tfprintf(stderr, "[engine] init_platform\\n");\n',
                 '\t\tfprintf(stderr, "[engine] run_main_loop\\n");\n',
                 '\t\tfprintf(stderr, "[engine] main loop ended\\n");\n'):
        dedupe_consecutive(_entry, _log, "entrypoint log")
    dedupe_consecutive(
        engine / "external/krkrz/base/ScriptMgnIntf.cpp",
        "\textern iTJSDispatch2 * TVPCreateNativeClass_KAGParser();\n"
        "\tREGISTER_OBJECT(KAGParser, TVPCreateNativeClass_KAGParser());\n",
        "KAGParser registration")
    dedupe_consecutive(
        engine / "src/core/sound/sdl2/WaveImpl.cpp",
        "\t\textern void AmagamiRegisterVorbisDecoder();\n"
        "\t\tAmagamiRegisterVorbisDecoder();\n",
        "vorbis decoder registration")
    dedupe_consecutive(
        _entry,
        "#include <cstdio>\n#include <exception>\n"
        "#include <cstdlib>\n"
        '#if defined(__APPLE__)\n#include "AmagamiShell.h"\n#endif\n',
        "entrypoint includes")
    dedupe_keep_first(
        engine / "src/config/iOSBundleInfo.plist.in",
        "\t<key>UIFileSharingEnabled</key>\n\t<true/>\n"
        "\t<key>LSSupportsOpeningDocumentsInPlace</key>\n\t<true/>\n",
        "Info.plist file sharing")
    dedupe_consecutive(
        engine / "src/core/sdl2/SDLApplication.cpp",
        "static int amagamiFingerCount = 0;\n"
        "static bool amagamiSuppressLeftUp = false;\n\n",
        "two-finger state")

    # 1. Shell entry point: resolve game folder before engine arg parsing.
    entry = engine / "src/core/sdl2/SDLEntrypoint.cpp"
    if '#include "AmagamiShell.h"' in entry.read_text(encoding="utf-8"):
        print("already patched entrypoint include")
    else:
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
    text = text.replace('MACOSX_BUNDLE_BUNDLE_VERSION "0.0.0"',
                        'MACOSX_BUNDLE_BUNDLE_VERSION "1.0"')
    text = text.replace('MACOSX_BUNDLE_SHORT_VERSION_STRING "dev"',
                        'MACOSX_BUNDLE_SHORT_VERSION_STRING "1.0"')
    text = text.replace('MACOSX_BUNDLE_LONG_VERSION_STRING "Development version"',
                        'MACOSX_BUNDLE_LONG_VERSION_STRING "1.0"')
    cmake.write_text(text, encoding="utf-8")
    print("patched bundle identity")

    # 5. File sharing so shell.log is visible in the Files app.
    plist = engine / "src/config/iOSBundleInfo.plist.in"
    if "<key>UIFileSharingEnabled</key>" in plist.read_text(
            encoding="utf-8"):
        print("already patched Info.plist file sharing")
    else:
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
    if "#include <cstdio>" in entry.read_text(encoding="utf-8"):
        print("already patched entrypoint diagnostics include")
    else:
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
    if "#include <cstdlib>" in entry.read_text(encoding="utf-8"):
        print("already patched entrypoint cstdlib include")
    else:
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


    # 8. Two-finger tap -> right click (integrated menu, see the
    #    Menus.tjs overlay in AmagamiShell.mm).
    #
    #    Why the old synthesis never opened anything (build #47 log:
    #    "amagami two-finger right click" reached the engine, then the
    #    scenario simply advanced): SDL posts the synthetic left
    #    mouse-down for the FIRST finger before its SDL_FINGERDOWN,
    #    and KAG advances dialogue on left mouse-DOWN
    #    (GraphicLayer.internalOnMouseDown -> onPrimaryClick), which
    #    also makes inStable false. By the time the second finger
    #    lands and the right click is synthesized,
    #    onPrimaryRightClick sees a running conductor and ignores it.
    #
    #    Fix: hold the synthetic left mouse-down for a short window.
    #    The mouse-move (hover / guide text) is still delivered
    #    immediately. If a second finger lands within the window,
    #    the held left down is cancelled, its up is swallowed, and a
    #    right down/up is posted instead. If the finger lifts first,
    #    down+up are delivered together on release (tap unchanged).
    #    If the finger stays down past the window (long press), the
    #    held down is flushed from sdl_process_events.
    sdl_app = engine / "src/core/sdl2/SDLApplication.cpp"

    # 8a. Held-left-down state, flush helper, and two-finger
    #     tracking. The tracking sits at the top of
    #     window_receive_event_input, BEFORE the hasDrawn /
    #     CanDeliverEvents gates: those gates drop events
    #     asymmetrically (a finger-down counted while the window
    #     is deliverable, its finger-up dropped while a
    #     transition/movie makes it undeliverable, or vice versa),
    #     which desynced the old plain counter inside the gated
    #     switch and made later two-finger taps vanish with no
    #     log trace in some scenes (build #54: every logged
    #     two-finger tap opened/closed correctly, the failing
    #     taps never logged at all). Track finger IDs instead,
    #     latch once per touch session so a bouncing finger
    #     (2->1->2) cannot open and instantly close the menu,
    #     and expire stale entries so a lost finger-up heals
    #     instead of breaking every later tap.
    replace_any(
        sdl_app,
        [
            # pristine
            "bool TVPWindowWindow::window_receive_event_input(SDL_Event event)\n{\n"
            "\tif (this->isBeingDeleted)\n"
            "\t{\n"
            "\t\tdelete this;\n"
            "\t\treturn false;\n"
            "\t}\n",
            # cached engine, build #33-#47 form
            "static int amagamiFingerCount = 0;\n"
            "static bool amagamiSuppressLeftUp = false;\n\n"
            "bool TVPWindowWindow::window_receive_event_input(SDL_Event event)\n{\n"
            "\t// amagami two-finger right click state above\n"
            "\tif (this->isBeingDeleted)\n"
            "\t{\n"
            "\t\tdelete this;\n"
            "\t\treturn false;\n"
            "\t}\n",
            # cached engine, build #48-#54 form
            "static int amagamiFingerCount = 0;\n"
            "static bool amagamiSuppressLeftUp = false;\n"
            "static bool amagamiHeldLeftDown = false;\n"
            "static Uint32 amagamiHeldLeftDownTick = 0;\n"
            "static int amagamiHeldLeftX = 0;\n"
            "static int amagamiHeldLeftY = 0;\n"
            "static tjs_uint32 amagamiHeldLeftShift = 0;\n"
            "// Window in which a second finger turns the tap into a\n"
            "// two-finger (right-click) tap instead of a left click.\n"
            "static const Uint32 amagamiTwoFingerWindowMs = 250;\n\n"
            "void TVPWindowWindow::AmagamiFlushHeldLeftDown()\n"
            "{\n"
            "\tif (!amagamiHeldLeftDown)\n"
            "\t{\n"
            "\t\treturn;\n"
            "\t}\n"
            "\tamagamiHeldLeftDown = false;\n"
            "\tif (this->TJSNativeInstance)\n"
            "\t{\n"
            "\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, amagamiHeldLeftX, amagamiHeldLeftY, tTVPMouseButton::mbLeft, amagamiHeldLeftShift));\n"
            "\t}\n"
            "}\n\n"
            "bool TVPWindowWindow::window_receive_event_input(SDL_Event event)\n{\n"
            "\t// amagami two-finger right click state above\n"
            "\tif (this->isBeingDeleted)\n"
            "\t{\n"
            "\t\tdelete this;\n"
            "\t\treturn false;\n"
            "\t}\n",
        ],
        "static int amagamiFingerCount = 0;\n"
        "static SDL_FingerID amagamiFingerIds[16];\n"
        "static Uint32 amagamiFingerIdTick[16];\n"
        "static int amagamiFingerIdCount = 0;\n"
        "static bool amagamiTwoFingerLatched = false;\n"
        "static bool amagamiSuppressLeftUp = false;\n"
        "static bool amagamiHeldLeftDown = false;\n"
        "static Uint32 amagamiHeldLeftDownTick = 0;\n"
        "static int amagamiHeldLeftX = 0;\n"
        "static int amagamiHeldLeftY = 0;\n"
        "static tjs_uint32 amagamiHeldLeftShift = 0;\n"
        "// Window in which a second finger turns the tap into a\n"
        "// two-finger (right-click) tap instead of a left click.\n"
        "static const Uint32 amagamiTwoFingerWindowMs = 250;\n\n"
        "void TVPWindowWindow::AmagamiFlushHeldLeftDown()\n"
        "{\n"
        "\tif (!amagamiHeldLeftDown)\n"
        "\t{\n"
        "\t\treturn;\n"
        "\t}\n"
        "\tamagamiHeldLeftDown = false;\n"
        "\tif (this->TJSNativeInstance)\n"
        "\t{\n"
        "\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, amagamiHeldLeftX, amagamiHeldLeftY, tTVPMouseButton::mbLeft, amagamiHeldLeftShift));\n"
        "\t}\n"
        "}\n\n"
        "bool TVPWindowWindow::window_receive_event_input(SDL_Event event)\n{\n"
        "\t// amagami two-finger right click state above\n"
        "\tif (this->isBeingDeleted)\n"
        "\t{\n"
        "\t\tdelete this;\n"
        "\t\treturn false;\n"
        "\t}\n"
        "\t// Amagami two-finger tracking before the hasDrawn /\n"
        "\t// CanDeliverEvents gates (see patch script 8a): finger\n"
        "\t// events must be counted even when the gates below\n"
        "\t// would drop them, or the count desyncs and later\n"
        "\t// two-finger taps silently do nothing.\n"
        "\tif (event.type == SDL_FINGERDOWN ||\n"
        "\t\tevent.type == SDL_FINGERUP)\n"
        "\t{\n"
        "\t\tUint32 now = SDL_GetTicks();\n"
        "\t\tif (event.type == SDL_FINGERDOWN)\n"
        "\t\t{\n"
        "\t\t\tfor (int i = 0; i < amagamiFingerIdCount; )\n"
        "\t\t\t{\n"
        "\t\t\t\tif (now - amagamiFingerIdTick[i] > 4000)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tamagamiFingerIdCount--;\n"
        "\t\t\t\t\tamagamiFingerIds[i] =\n"
        "\t\t\t\t\t\tamagamiFingerIds[amagamiFingerIdCount];\n"
        "\t\t\t\t\tamagamiFingerIdTick[i] =\n"
        "\t\t\t\t\t\tamagamiFingerIdTick[amagamiFingerIdCount];\n"
        "\t\t\t\t}\n"
        "\t\t\t\telse\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\ti++;\n"
        "\t\t\t\t}\n"
        "\t\t\t}\n"
        "\t\t\tif (amagamiFingerIdCount < 2)\n"
        "\t\t\t{\n"
        "\t\t\t\tamagamiTwoFingerLatched = false;\n"
        "\t\t\t}\n"
        "\t\t\tbool known = false;\n"
        "\t\t\tfor (int i = 0; i < amagamiFingerIdCount; i++)\n"
        "\t\t\t{\n"
        "\t\t\t\tif (amagamiFingerIds[i] ==\n"
        "\t\t\t\t\tevent.tfinger.fingerId)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tknown = true;\n"
        "\t\t\t\t\tamagamiFingerIdTick[i] = now;\n"
        "\t\t\t\t}\n"
        "\t\t\t}\n"
        "\t\t\tif (!known && amagamiFingerIdCount < 16)\n"
        "\t\t\t{\n"
        "\t\t\t\tamagamiFingerIds[amagamiFingerIdCount] =\n"
        "\t\t\t\t\tevent.tfinger.fingerId;\n"
        "\t\t\t\tamagamiFingerIdTick[amagamiFingerIdCount] = now;\n"
        "\t\t\t\tamagamiFingerIdCount++;\n"
        "\t\t\t}\n"
        "\t\t\tamagamiFingerCount = amagamiFingerIdCount;\n"
        "\t\t\tTVPAddLog(ttstr(\"amagami finger down count=\") +\n"
        "\t\t\t\tttstr(amagamiFingerCount));\n"
        "\t\t\tif (amagamiFingerCount >= 2 &&\n"
        "\t\t\t\t!amagamiTwoFingerLatched)\n"
        "\t\t\t{\n"
        "\t\t\t\tamagamiTwoFingerLatched = true;\n"
        "\t\t\t\t// Cancel the held left down so the tap neither\n"
        "\t\t\t\t// advances dialogue nor clicks a button; swallow\n"
        "\t\t\t\t// its up.\n"
        "\t\t\t\tamagamiHeldLeftDown = false;\n"
        "\t\t\t\tamagamiSuppressLeftUp = true;\n"
        "\t\t\t\tTVPAddLog(ttstr(\"amagami two-finger right click\"));\n"
        "\t\t\t\tif (this->TJSNativeInstance)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\ttjs_uint32 s =\n"
        "\t\t\t\t\t\tTVP_TShiftState_To_uint32(GetShiftState());\n"
        "\t\t\t\t\ts |= GetMouseButtonState();\n"
        "\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
        "\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
        "\t\t\t\t}\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t\telse\n"
        "\t\t{\n"
        "\t\t\tfor (int i = 0; i < amagamiFingerIdCount; i++)\n"
        "\t\t\t{\n"
        "\t\t\t\tif (amagamiFingerIds[i] ==\n"
        "\t\t\t\t\tevent.tfinger.fingerId)\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tamagamiFingerIdCount--;\n"
        "\t\t\t\t\tamagamiFingerIds[i] =\n"
        "\t\t\t\t\t\tamagamiFingerIds[amagamiFingerIdCount];\n"
        "\t\t\t\t\tamagamiFingerIdTick[i] =\n"
        "\t\t\t\t\t\tamagamiFingerIdTick[amagamiFingerIdCount];\n"
        "\t\t\t\t\tbreak;\n"
        "\t\t\t\t}\n"
        "\t\t\t}\n"
        "\t\t\tamagamiFingerCount = amagamiFingerIdCount;\n"
        "\t\t\tTVPAddLog(ttstr(\"amagami finger up count=\") +\n"
        "\t\t\t\tttstr(amagamiFingerCount));\n"
        "\t\t\tif (amagamiFingerCount == 0)\n"
        "\t\t\t{\n"
        "\t\t\t\tamagamiTwoFingerLatched = false;\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t}\n",
        "two-finger held state",
    )

    # 8b. Flush method declaration on the window class.
    replace_once(
        sdl_app,
        "\tvoid TranslateWindowToDrawArea(int &x, int &y);\n",
        "\tvoid TranslateWindowToDrawArea(int &x, int &y);\n"
        "\tvoid AmagamiFlushHeldLeftDown();\n",
        "two-finger flush declaration",
    )

    # 8c. Hold the synthetic left down; flush it before the matching
    #     up; swallow the up after a two-finger tap.
    replace_any(
        sdl_app,
        [
            # pristine
            "\t\t\t\tcase SDL_MOUSEBUTTONDOWN:\n"
            "\t\t\t\tcase SDL_MOUSEBUTTONUP:\n"
            "\t\t\t\t{\n"
            "\t\t\t\t\tif (SDL_IsTextInputActive() && this->imeCompositionStr)",
            # cached engine, build #33-#47 form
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
        ],
        "\t\t\t\tcase SDL_MOUSEBUTTONDOWN:\n"
        "\t\t\t\tcase SDL_MOUSEBUTTONUP:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tif (event.button.button == SDL_BUTTON_LEFT &&\n"
        "\t\t\t\t\t\tevent.button.which == SDL_TOUCH_MOUSEID)\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\tif (event.type == SDL_MOUSEBUTTONDOWN)\n"
        "\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t// Hold the down: a second finger within\n"
        "\t\t\t\t\t\t\t// the window makes this a right click,\n"
        "\t\t\t\t\t\t\t// and KAG would already have advanced\n"
        "\t\t\t\t\t\t\t// dialogue on this left down. Deliver\n"
        "\t\t\t\t\t\t\t// the move now so hover/guide text\n"
        "\t\t\t\t\t\t\t// still appears on the first tap.\n"
        "\t\t\t\t\t\t\tthis->lastMouseX = event.button.x;\n"
        "\t\t\t\t\t\t\tthis->lastMouseY = event.button.y;\n"
        "\t\t\t\t\t\t\tthis->TranslateWindowToDrawArea(this->lastMouseX, this->lastMouseY);\n"
        "\t\t\t\t\t\t\tamagamiHeldLeftDown = true;\n"
        "\t\t\t\t\t\t\tamagamiHeldLeftDownTick = SDL_GetTicks();\n"
        "\t\t\t\t\t\t\tamagamiHeldLeftX = this->lastMouseX;\n"
        "\t\t\t\t\t\t\tamagamiHeldLeftY = this->lastMouseY;\n"
        "\t\t\t\t\t\t\tamagamiHeldLeftShift = s;\n"
        "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseMoveInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, s & ~ssLeft));\n"
        "\t\t\t\t\t\t\treturn true;\n"
        "\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\tif (amagamiSuppressLeftUp)\n"
        "\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\tamagamiSuppressLeftUp = false;\n"
        "\t\t\t\t\t\t\treturn true;\n"
        "\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t// Released inside the window: deliver the\n"
        "\t\t\t\t\t\t// held down first, then fall through to\n"
        "\t\t\t\t\t\t// the normal click/up handling below.\n"
        "\t\t\t\t\t\tthis->AmagamiFlushHeldLeftDown();\n"
        "\t\t\t\t\t}\n"
        "\t\t\t\t\tif (SDL_IsTextInputActive() && this->imeCompositionStr)",
        "two-finger hold left down",
    )

    # 8d. Finger counting used to live here, inside the
    #     hasDrawn / CanDeliverEvents gated switch; it moved to
    #     the top of window_receive_event_input in 8a (build
    #     #55) so dropped events cannot desync it. This step now
    #     only strips the old counting back to the pristine
    #     switch header on cached engines; on a pristine tree
    #     the header is already present and this is a no-op.
    replace_any(
        sdl_app,
        [
            # cached engine, build #46-#47 form
            "\t\t\t\tcase SDL_FINGERDOWN:\n"
            "\t\t\t\tcase SDL_FINGERUP:\n"
            "\t\t\t\t{\n"
            "\t\t\t\t\tif (event.type == SDL_FINGERDOWN)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tamagamiFingerCount++;\n"
            "\t\t\t\t\t\tif (amagamiFingerCount == 2)\n"
            "\t\t\t\t\t\t{\n"
            "\t\t\t\t\t\t\tamagamiSuppressLeftUp = true;\n"
            "\t\t\t\t\t\t\tTVPAddLog(ttstr(\"amagami two-finger right click\"));\n"
            "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
            "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
            "\t\t\t\t\t\t}\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\telse if (amagamiFingerCount > 0)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tamagamiFingerCount--;\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\tswitch (event.tfinger.type)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tcase SDL_FINGERDOWN:",
            # cached engine, build #33-#45 form (no log / shift strip)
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
            # cached engine, build #48-#54 form
            "\t\t\t\tcase SDL_FINGERDOWN:\n"
            "\t\t\t\tcase SDL_FINGERUP:\n"
            "\t\t\t\t{\n"
            "\t\t\t\t\tif (event.type == SDL_FINGERDOWN)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tamagamiFingerCount++;\n"
            "\t\t\t\t\t\tif (amagamiFingerCount == 2)\n"
            "\t\t\t\t\t\t{\n"
            "\t\t\t\t\t\t\t// Cancel the held left down so the\n"
            "\t\t\t\t\t\t\t// tap neither advances dialogue nor\n"
            "\t\t\t\t\t\t\t// clicks a button; swallow its up.\n"
            "\t\t\t\t\t\t\tamagamiHeldLeftDown = false;\n"
            "\t\t\t\t\t\t\tamagamiSuppressLeftUp = true;\n"
            "\t\t\t\t\t\t\tTVPAddLog(ttstr(\"amagami two-finger right click\"));\n"
            "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
            "\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, this->lastMouseX, this->lastMouseY, tTVPMouseButton::mbRight, s & ~ssLeft));\n"
            "\t\t\t\t\t\t}\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\telse if (amagamiFingerCount > 0)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tamagamiFingerCount--;\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\tswitch (event.tfinger.type)\n"
            "\t\t\t\t\t{\n"
            "\t\t\t\t\t\tcase SDL_FINGERDOWN:",
        ],
        "\t\t\t\tcase SDL_FINGERDOWN:\n"
        "\t\t\t\tcase SDL_FINGERUP:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tswitch (event.tfinger.type)\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\tcase SDL_FINGERDOWN:",
        "two-finger right click",
    )

    # 8e. KAG's onPrimaryRightClick checks getKeyState(VK_LBUTTON):
    #     hide the synthetic left button while it is held or while a
    #     two-finger tap is in flight, so the game does not enter
    #     auto mode instead of opening the menu.
    replace_any(
        sdl_app,
        [
            # pristine
            "bool TVPGetKeyMouseAsyncState(tjs_uint keycode, bool getcurrent)\n"
            "{\n"
            "\tif (keycode >= VK_LBUTTON && keycode <= VK_XBUTTON2 && keycode != VK_CANCEL)",
            # cached engine, build #46-#47 form
            "bool TVPGetKeyMouseAsyncState(tjs_uint keycode, bool getcurrent)\n"
            "{\n"
            "\tif (keycode == VK_LBUTTON && amagamiSuppressLeftUp)\n"
            "\t{\n"
            "\t\treturn false;\n"
            "\t}\n"
            "\tif (keycode >= VK_LBUTTON && keycode <= VK_XBUTTON2 && keycode != VK_CANCEL)",
        ],
        "bool TVPGetKeyMouseAsyncState(tjs_uint keycode, bool getcurrent)\n"
        "{\n"
        "\tif (keycode == VK_LBUTTON &&\n"
        "\t\t(amagamiSuppressLeftUp || amagamiHeldLeftDown))\n"
        "\t{\n"
        "\t\treturn false;\n"
        "\t}\n"
        "\tif (keycode >= VK_LBUTTON && keycode <= VK_XBUTTON2 && keycode != VK_CANCEL)",
        "two-finger hide left button state",
    )

    # 8f. Long-press check in sdl_process_events. This replaces
    #     the old flush-at-250ms behaviour: the held left down is
    #     kept for the full 3s long-press window, then cancelled
    #     (release swallowed, so letting go neither advances
    #     dialogue nor clicks whatever the rclick menu put under
    #     the finger; the menu stays up after release). The wake
    #     timer is armed/cancelled here rather than in the touch
    #     handlers so no insertion lands inside the 8a/8c/8d
    #     replace_any blocks (that would break cached re-apply).
    replace_any(
        sdl_app,
        [
            # cached engine, build #48-#52 form (flush at 250ms)
            "void sdl_process_events()\n"
            "{\n"
            "\tif (!SDL_WasInit(SDL_INIT_EVENTS))\n"
            "\t{\n"
            "\t\treturn;\n"
            "\t}\n"
            "\tif (amagamiHeldLeftDown && _currentWindowWindow &&\n"
            "\t\tSDL_GetTicks() - amagamiHeldLeftDownTick >=\n"
            "\t\t\tamagamiTwoFingerWindowMs)\n"
            "\t{\n"
            "\t\t_currentWindowWindow->AmagamiFlushHeldLeftDown();\n"
            "\t}\n",
            # pristine
            "void sdl_process_events()\n"
            "{\n"
            "\tif (!SDL_WasInit(SDL_INIT_EVENTS))\n"
            "\t{\n"
            "\t\treturn;\n"
            "\t}\n",
        ],
        "void sdl_process_events()\n"
        "{\n"
        "\tif (!SDL_WasInit(SDL_INIT_EVENTS))\n"
        "\t{\n"
        "\t\treturn;\n"
        "\t}\n"
        "\tif (amagamiHeldLeftDown && _currentWindowWindow)\n"
        "\t{\n"
        "\t\tif (!amagamiLongPressTimerArmed ||\n"
        "\t\t\tamagamiLongPressTimerTick != amagamiHeldLeftDownTick)\n"
        "\t\t{\n"
        "\t\t\tif (amagamiLongPressTimer)\n"
        "\t\t\t{\n"
        "\t\t\t\tSDL_RemoveTimer(amagamiLongPressTimer);\n"
        "\t\t\t}\n"
        "\t\t\tUint32 elapsed =\n"
        "\t\t\t\tSDL_GetTicks() - amagamiHeldLeftDownTick;\n"
        "\t\t\tif (!amagamiLongPressWakeEventType)\n"
        "\t\t\t{\n"
        "\t\t\t\tamagamiLongPressWakeEventType =\n"
        "\t\t\t\t\tSDL_RegisterEvents(1);\n"
        "\t\t\t}\n"
        "\t\t\tamagamiLongPressTimer = SDL_AddTimer(\n"
        "\t\t\t\telapsed < amagamiLongPressMs\n"
        "\t\t\t\t\t? amagamiLongPressMs - elapsed : 1,\n"
        "\t\t\t\tAmagamiLongPressWake, nullptr);\n"
        "\t\t\tamagamiLongPressTimerArmed = true;\n"
        "\t\t\tamagamiLongPressTimerTick = amagamiHeldLeftDownTick;\n"
        "\t\t}\n"
        "\t\tif (amagamiFingerCount == 1 &&\n"
        "\t\t\tSDL_GetTicks() - amagamiHeldLeftDownTick >=\n"
        "\t\t\t\tamagamiLongPressMs)\n"
        "\t\t{\n"
        "\t\t\tamagamiHeldLeftDown = false;\n"
        "\t\t\tamagamiSuppressLeftUp = true;\n"
        "\t\t\tTVPAddLog(ttstr(\"amagami long-press right click\"));\n"
        "\t\t\t_currentWindowWindow->AmagamiPostLongPressRightClick();\n"
        "\t\t}\n"
        "\t}\n"
        "\telse if (amagamiLongPressTimerArmed)\n"
        "\t{\n"
        "\t\tif (amagamiLongPressTimer)\n"
        "\t\t{\n"
        "\t\t\tSDL_RemoveTimer(amagamiLongPressTimer);\n"
        "\t\t\tamagamiLongPressTimer = 0;\n"
        "\t\t}\n"
        "\t\tamagamiLongPressTimerArmed = false;\n"
        "\t}\n",
        "long-press fire",
    )

    # 8g. One-finger long press (3s) -> game rclick menu. The held
    #     left down is withheld for the whole window (see 8f), so
    #     holding neither advances dialogue (left-down) nor skips
    #     (VK_LBUTTON is hidden while held, see 8e). A second finger
    #     at any point still cancels the held down and opens the
    #     integrated menu (8d); dragging past a small threshold
    #     flushes the left down and cancels the long press (8h).
    #     The long-press right click carries ssAlt so the script
    #     overlay can tell it apart from the two-finger right
    #     click: ssAlt opens the game's own rclick menu, plain
    #     opens the integrated menu.
    #     NOTE: keep these insertions out of the 8a/8c/8d
    #     replace_any blocks; inserting inside their `new` text
    #     breaks cached-engine re-application (no variant matches
    #     the already-patched form). Timer arming/cancelling is
    #     therefore done from sdl_process_events (8i), not from
    #     the touch handlers.
    replace_once(
        sdl_app,
        "\tvoid AmagamiFlushHeldLeftDown();\n",
        "\tvoid AmagamiFlushHeldLeftDown();\n"
        "\tvoid AmagamiPostLongPressRightClick();\n",
        "long-press declaration",
    )
    replace_once(
        sdl_app,
        "void sdl_process_events()\n"
        "{\n",
        "// One-finger hold time that opens the game rclick menu.\n"
        "static const Uint32 amagamiLongPressMs = 3000;\n"
        "static SDL_TimerID amagamiLongPressTimer = 0;\n"
        "static bool amagamiLongPressTimerArmed = false;\n"
        "static Uint32 amagamiLongPressTimerTick = 0;\n"
        "// The main loop blocks in SDL_WaitEvent while idle at a\n"
        "// click wait, so a still finger produces no events to\n"
        "// notice the 3s mark with. This timer just wakes the loop;\n"
        "// sdl_process_events does the actual long-press check.\n"
        "static Uint32 amagamiLongPressWakeEventType = 0;\n"
        "static Uint32 SDLCALL AmagamiLongPressWake(Uint32 interval, void *param)\n"
        "{\n"
        "\tif (!amagamiLongPressWakeEventType)\n"
        "\t{\n"
        "\t\treturn 0;\n"
        "\t}\n"
        "\tSDL_Event event;\n"
        "\tSDL_zero(event);\n"
        "\tevent.type = amagamiLongPressWakeEventType;\n"
        "\tSDL_PushEvent(&event);\n"
        "\treturn 0;\n"
        "}\n\n"
        "void TVPWindowWindow::AmagamiPostLongPressRightClick()\n"
        "{\n"
        "\tif (!this->TJSNativeInstance)\n"
        "\t{\n"
        "\t\treturn;\n"
        "\t}\n"
        "\t// ssAlt marks this as the long-press (game rclick menu)\n"
        "\t// right click, as opposed to the plain two-finger\n"
        "\t// (integrated menu) right click.\n"
        "\ttjs_uint32 s = (amagamiHeldLeftShift & ~ssLeft) | ssAlt;\n"
        "\tTVPPostInputEvent(new tTVPOnMouseDownInputEvent(this->TJSNativeInstance, amagamiHeldLeftX, amagamiHeldLeftY, tTVPMouseButton::mbRight, s));\n"
        "\tTVPPostInputEvent(new tTVPOnMouseUpInputEvent(this->TJSNativeInstance, amagamiHeldLeftX, amagamiHeldLeftY, tTVPMouseButton::mbRight, s));\n"
        "}\n\n"
        "void sdl_process_events()\n"
        "{\n",
        "long-press state and post",
    )

    # 8h. Dragging cancels the long press: flush the held left down
    #     so drag/hover behaviour is unchanged, and the hold no
    #     longer counts toward the 3s menu.
    replace_once(
        sdl_app,
        "\t\t\t\tcase SDL_MOUSEMOTION:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tthis->RestoreMouseCursor();\n"
        "\t\t\t\t\tthis->lastMouseX = event.motion.x;\n"
        "\t\t\t\t\tthis->lastMouseY = event.motion.y;\n"
        "\t\t\t\t\tthis->TranslateWindowToDrawArea(this->lastMouseX, this->lastMouseY);\n",
        "\t\t\t\tcase SDL_MOUSEMOTION:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tthis->RestoreMouseCursor();\n"
        "\t\t\t\t\tthis->lastMouseX = event.motion.x;\n"
        "\t\t\t\t\tthis->lastMouseY = event.motion.y;\n"
        "\t\t\t\t\tthis->TranslateWindowToDrawArea(this->lastMouseX, this->lastMouseY);\n"
        "\t\t\t\t\tif (amagamiHeldLeftDown &&\n"
        "\t\t\t\t\t\tevent.motion.which == SDL_TOUCH_MOUSEID)\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\tint dx = this->lastMouseX - amagamiHeldLeftX;\n"
        "\t\t\t\t\t\tint dy = this->lastMouseY - amagamiHeldLeftY;\n"
        "\t\t\t\t\t\tif (dx * dx + dy * dy > 24 * 24)\n"
        "\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\tthis->AmagamiFlushHeldLeftDown();\n"
        "\t\t\t\t\t\t}\n"
        "\t\t\t\t\t}\n",
        "long-press drag cancel",
    )

    # 8j. Long-press wake event type (build #53 crash fix). The wake
    #     timer originally pushed a bare SDL_USEREVENT, but the
    #     engine's NativeEventQueue registers its custom event type
    #     with SDL_RegisterEvents(1), which hands out SDL_USEREVENT
    #     itself as the first user event type. sdl_process_events
    #     therefore mistook the wake event for a native event and
    #     called ((NativeEvent*)event.user.data2)->HandleEvent()
    #     with data2 == nullptr: signal 11 inside sdl_process_events
    #     right after "amagami long-press right click" was logged.
    #     Register a dedicated event type for the wake-up instead
    #     and ignore it in the poll loop (the long-press check at
    #     the top of sdl_process_events already handled it).
    #     These are separate small replace_once patches so they
    #     apply cleanly on top of the cached build-#53 engine form
    #     as well as a pristine tree (8f/8g run first either way).
    replace_once(
        sdl_app,
        "static Uint32 SDLCALL AmagamiLongPressWake(Uint32 interval, void *param)\n"
        "{\n"
        "\tSDL_Event event;\n"
        "\tSDL_zero(event);\n"
        "\tevent.type = SDL_USEREVENT;\n",
        "static Uint32 amagamiLongPressWakeEventType = 0;\n"
        "static Uint32 SDLCALL AmagamiLongPressWake(Uint32 interval, void *param)\n"
        "{\n"
        "\tif (!amagamiLongPressWakeEventType)\n"
        "\t{\n"
        "\t\treturn 0;\n"
        "\t}\n"
        "\tSDL_Event event;\n"
        "\tSDL_zero(event);\n"
        "\tevent.type = amagamiLongPressWakeEventType;\n",
        "long-press wake event type",
    )
    replace_once(
        sdl_app,
        "\t\t\tamagamiLongPressTimer = SDL_AddTimer(\n",
        "\t\t\tif (!amagamiLongPressWakeEventType)\n"
        "\t\t\t{\n"
        "\t\t\t\tamagamiLongPressWakeEventType =\n"
        "\t\t\t\t\tSDL_RegisterEvents(1);\n"
        "\t\t\t}\n"
        "\t\t\tamagamiLongPressTimer = SDL_AddTimer(\n",
        "long-press wake event registration",
    )
    replace_once(
        sdl_app,
        "\t\tif (event.type == NativeEventQueueImplement::native_event_queue_custom_event_type)\n"
        "\t\t{\n"
        "\t\t\t((NativeEvent*)event.user.data2)->HandleEvent();\n"
        "\t\t}\n"
        "\t\telse\n"
        "#endif\n"
        "\t\tif (_currentWindowWindow)\n",
        "\t\tif (amagamiLongPressWakeEventType &&\n"
        "\t\t\tevent.type == amagamiLongPressWakeEventType)\n"
        "\t\t{\n"
        "\t\t\t// Long-press wake-up only; handled by the check\n"
        "\t\t\t// at the top of sdl_process_events.\n"
        "\t\t}\n"
        "\t\telse if (event.type == NativeEventQueueImplement::native_event_queue_custom_event_type)\n"
        "\t\t{\n"
        "\t\t\t((NativeEvent*)event.user.data2)->HandleEvent();\n"
        "\t\t}\n"
        "\t\telse\n"
        "#endif\n"
        "\t\tif (_currentWindowWindow)\n",
        "long-press wake event ignore",
    )

    # 8i. SDL's launch-screen controller reports all orientations
    #     and refuses autorotation, so the app starts portrait and
    #     visibly rotates when the landscape launcher window appears
    #     (build #47: launcher itself already appeared landscape,
    #     with no transition). Pin it to landscape like the rest of
    #     the app.
    sdl_delegate = (engine / "external/SDL/src/video/uikit"
                    / "SDL_uikitappdelegate.m")
    if sdl_delegate.exists():
        replace_once(
            sdl_delegate,
            "- (BOOL)shouldAutorotate\n"
            "{\n"
            "    /* If YES, the launch image will be incorrectly rotated in some cases. */\n"
            "    return NO;\n"
            "}\n"
            "\n"
            "- (NSUInteger)supportedInterfaceOrientations\n"
            "{\n"
            "    /* We keep the supported orientations unrestricted to avoid the case where\n"
            "     * there are no common orientations between the ones set in Info.plist and\n"
            "     * the ones set here (it will cause an exception in that case.) */\n"
            "    return UIInterfaceOrientationMaskAll;\n"
            "}",
            "- (BOOL)shouldAutorotate\n"
            "{\n"
            "    /* Amagami: landscape-only app; let the launch screen\n"
            "     * rotate to landscape instead of starting portrait. */\n"
            "    return YES;\n"
            "}\n"
            "\n"
            "- (NSUInteger)supportedInterfaceOrientations\n"
            "{\n"
            "    /* Amagami: match the landscape-only Info.plist so the\n"
            "     * app never starts portrait and rotates visibly. */\n"
            "    return UIInterfaceOrientationMaskLandscape;\n"
            "}",
            "SDL launch screen landscape",
        )

    # 8k. Hangul jamo composition for the name-entry edit fields.
    #     SDL's iOS keyboard path (SDL_uikitviewcontroller) never
    #     reports marked/composing text -- there is no
    #     SDL_SendEditingText call on iOS at all -- so each jamo
    #     keystroke arrives as its own SDL_TEXTINPUT event and the
    #     edit layer inserted them one by one ("마니" typed as
    #     ㅁㅏㄴㅣ, build #55 name-change screen). Compose jamo
    #     natively with a two-set automaton: the composition is
    #     shown as one character and replaced in place (VK_BACK +
    #     key press, like the SDL_TEXTEDITING path), backspace
    #     decomposes one jamo step, and a tap / caret key / other
    #     character commits it. Already-composed syllables and
    #     non-jamo text pass through unchanged. The anchors are in
    #     regions no earlier patch touches, so they apply cleanly
    #     on both a pristine tree and the cached patched engine.
    replace_once(
        sdl_app,
        "void TVPWindowWindow::window_receive_event(SDL_Event event)\n"
        "{\n"
        "\tif (this->isBeingDeleted)\n",
        AMAGAMI_HANGUL_HELPERS +
        "void TVPWindowWindow::window_receive_event(SDL_Event event)\n"
        "{\n"
        "\t// Amagami: a tap or caret-moving key commits any Hangul\n"
        "\t// composition in progress (see 8k). Jamo key-downs from\n"
        "\t// the software keyboard must not commit it: SDL sends a\n"
        "\t// key-down with an unknown scancode before each jamo\n"
        "\t// SDL_TEXTINPUT.\n"
        "\tif (event.type == SDL_MOUSEBUTTONDOWN ||\n"
        "\t\tevent.type == SDL_FINGERDOWN ||\n"
        "\t\t(event.type == SDL_KEYDOWN &&\n"
        "\t\t\t(event.key.keysym.sym == SDLK_LEFT ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_RIGHT ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_UP ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_DOWN ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_HOME ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_END ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_DELETE ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_RETURN ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_ESCAPE ||\n"
        "\t\t\t\tevent.key.keysym.sym == SDLK_TAB)))\n"
        "\t{\n"
        "\t\tAmagamiHangulFlush();\n"
        "\t}\n"
        "\tif (this->isBeingDeleted)\n",
        "hangul composition helpers",
    )
    replace_once(
        sdl_app,
        "\t\t\t\tcase SDL_TEXTINPUT:\n"
        "\t\t\t\tcase SDL_TEXTEDITING:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tif (!SDL_IsTextInputActive())\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\treturn;\n"
        "\t\t\t\t\t}\n",
        "\t\t\t\tcase SDL_TEXTINPUT:\n"
        "\t\t\t\tcase SDL_TEXTEDITING:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tif (!SDL_IsTextInputActive())\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\treturn;\n"
        "\t\t\t\t\t}\n"
        "\t\t\t\t\t// Amagami: compose Hangul jamo (see 8k).\n"
        "\t\t\t\t\t// Only when no SDL_TEXTEDITING composition\n"
        "\t\t\t\t\t// is in flight; that path keeps its own\n"
        "\t\t\t\t\t// replacement logic below.\n"
        "\t\t\t\t\tif (event.type == SDL_TEXTINPUT &&\n"
        "\t\t\t\t\t\t!this->imeCompositionLen)\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\tsize_t hangul_len =\n"
        "\t\t\t\t\t\t\tTVPUtf8ToWideCharString(\n"
        "\t\t\t\t\t\t\t\t(const char*)(event.text.text),\n"
        "\t\t\t\t\t\t\t\tnullptr);\n"
        "\t\t\t\t\t\tif (hangul_len == (size_t)-1)\n"
        "\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\treturn;\n"
        "\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\ttjs_char *hangul_buffer =\n"
        "\t\t\t\t\t\t\tnew tjs_char[hangul_len + 1];\n"
        "\t\t\t\t\t\tTVPUtf8ToWideCharString(\n"
        "\t\t\t\t\t\t\t(const char*)(event.text.text),\n"
        "\t\t\t\t\t\t\thangul_buffer);\n"
        "\t\t\t\t\t\tfor (size_t i = 0; i < hangul_len; i++)\n"
        "\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\tAmagamiHangulAction actions[4];\n"
        "\t\t\t\t\t\t\tbool was_composing =\n"
        "\t\t\t\t\t\t\t\tAmagamiHangulComposing();\n"
        "\t\t\t\t\t\t\tint count = AmagamiHangulFeed(\n"
        "\t\t\t\t\t\t\t\t(int)hangul_buffer[i], actions);\n"
        "\t\t\t\t\t\t\tif (count < 0)\n"
        "\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\tAmagamiHangulFlush();\n"
        "\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyPressInputEvent(this->TJSNativeInstance, hangul_buffer[i]));\n"
        "\t\t\t\t\t\t\t\tcontinue;\n"
        "\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t\tif (!was_composing)\n"
        "\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\tTVPAddLog(ttstr(\"amagami hangul compose\"));\n"
        "\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t\tfor (int j = 0; j < count; j++)\n"
        "\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\tif (actions[j].kind == 1)\n"
        "\t\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyDownInputEvent(this->TJSNativeInstance, VK_BACK, 0));\n"
        "\t\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyUpInputEvent(this->TJSNativeInstance, VK_BACK, 0));\n"
        "\t\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t\t\telse\n"
        "\t\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyPressInputEvent(this->TJSNativeInstance, (tjs_char)actions[j].ch));\n"
        "\t\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\tdelete[] hangul_buffer;\n"
        "\t\t\t\t\t\treturn;\n"
        "\t\t\t\t\t}\n",
        "hangul composition text input",
    )
    replace_once(
        sdl_app,
        "\t\t\t\tcase SDL_KEYDOWN:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\tif (SDL_IsTextInputActive())\n",
        "\t\t\t\tcase SDL_KEYDOWN:\n"
        "\t\t\t\t{\n"
        "\t\t\t\t\t// Amagami: backspace decomposes the Hangul\n"
        "\t\t\t\t\t// composition one jamo step (see 8k)\n"
        "\t\t\t\t\t// instead of deleting the whole syllable.\n"
        "\t\t\t\t\tif (event.key.keysym.sym == SDLK_BACKSPACE &&\n"
        "\t\t\t\t\t\tAmagamiHangulComposing())\n"
        "\t\t\t\t\t{\n"
        "\t\t\t\t\t\tAmagamiHangulAction actions[4];\n"
        "\t\t\t\t\t\tint count =\n"
        "\t\t\t\t\t\t\tAmagamiHangulBackspace(actions);\n"
        "\t\t\t\t\t\tfor (int j = 0; j < count; j++)\n"
        "\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\tif (actions[j].kind == 1)\n"
        "\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyDownInputEvent(this->TJSNativeInstance, VK_BACK, 0));\n"
        "\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyUpInputEvent(this->TJSNativeInstance, VK_BACK, 0));\n"
        "\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t\telse\n"
        "\t\t\t\t\t\t\t{\n"
        "\t\t\t\t\t\t\t\tTVPPostInputEvent(new tTVPOnKeyPressInputEvent(this->TJSNativeInstance, (tjs_char)actions[j].ch));\n"
        "\t\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\t}\n"
        "\t\t\t\t\t\treturn true;\n"
        "\t\t\t\t\t}\n"
        "\t\t\t\t\tif (SDL_IsTextInputActive())\n",
        "hangul composition backspace",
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
