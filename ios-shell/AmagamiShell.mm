// AmagamiShell.mm - iOS shell for the Amagami Kirikiri port.
// Folder picker + security-scoped bookmark, sandbox project folder with
// symlinks into the game folder, and runtime script overlay generation
// from the user's own data.xp3. No game data is bundled.
#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <AVFoundation/AVFoundation.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#include <zlib.h>
#include <cstring>
#include <string>
#include <vector>
#import "AmagamiShell.h"

// Crash diagnostics: write a backtrace to Documents/crash.log.
#include <csignal>
#include <execinfo.h>
#include <fcntl.h>
#include <unistd.h>
static char gCrashLogPath[1024] = {0};
static void CrashHandler(int sig)
{
    int fd = open(gCrashLogPath, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) {
        char buf[64];
        int n = snprintf(buf, sizeof(buf), "signal %d\n", sig);
        write(fd, buf, n);
        void *frames[64];
        int count = backtrace(frames, 64);
        backtrace_symbols_fd(frames, count, fd);
        close(fd);
    }
    signal(sig, SIG_DFL);
    raise(sig);
}
static void InstallCrashHandler(void)
{
    NSString *docs = NSSearchPathForDirectoriesInDomains(
        NSDocumentDirectory, NSUserDomainMask, YES).firstObject;
    NSString *path = [docs stringByAppendingPathComponent:@"crash.log"];
    strncpy(gCrashLogPath, path.UTF8String, sizeof(gCrashLogPath) - 1);
    signal(SIGSEGV, CrashHandler);
    signal(SIGABRT, CrashHandler);
    signal(SIGBUS, CrashHandler);
    signal(SIGILL, CrashHandler);
}

static NSURL *gGameFolder = nil; // retained, security scope held open
static NSString *gProjectPath = nil;
static NSString *gDataPath = nil;

static void ShellLog(NSString *msg)
{
    NSLog(@"[amagami-shell] %@", msg);
    if (gDataPath) {
        NSString *docs = NSSearchPathForDirectoriesInDomains(
            NSDocumentDirectory, NSUserDomainMask, YES).firstObject;
        NSString *logPath = [docs stringByAppendingPathComponent:@"shell.log"];
        NSString *line = [NSString stringWithFormat:@"%@ %@\n", [NSDate date], msg];
        NSFileHandle *fh = [NSFileHandle fileHandleForWritingAtPath:logPath];
        if (!fh) {
            [line writeToFile:logPath atomically:NO encoding:NSUTF8StringEncoding error:nil];
        } else {
            [fh seekToEndOfFile];
            [fh writeData:[line dataUsingEncoding:NSUTF8StringEncoding]];
            [fh closeFile];
        }
    }
}

#pragma mark - XP3 script extraction

static uint64_t ReadLE64(const uint8_t *p)
{
    uint64_t v = 0;
    for (int i = 7; i >= 0; i--) v = (v << 8) | p[i];
    return v;
}
static uint32_t ReadLE32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static uint16_t ReadLE16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static NSData *InflateData(NSData *data, NSUInteger origSize)
{
    NSMutableData *out = [NSMutableData dataWithLength:origSize];
    uLongf destLen = origSize;
    int rc = uncompress((Bytef *)out.mutableBytes, &destLen,
                        (const Bytef *)data.bytes, (uLong)data.length);
    if (rc != Z_OK) return nil;
    out.length = destLen;
    return out;
}

// Extracts one entry (UTF-16LE script) from an unprotected XP3 archive.
static NSString *ExtractXP3Script(NSString *xp3Path, NSString *entryName)
{
    NSFileHandle *fh = [NSFileHandle fileHandleForReadingAtPath:xp3Path];
    if (!fh) return nil;
    NSData *head = [fh readDataOfLength:19];
    static const uint8_t magic[11] = {'X','P','3','\r','\n',' ','\n',0x1a,0x8b,'g',0x01};
    if (head.length < 19 || memcmp(head.bytes, magic, 11) != 0) { [fh closeFile]; return nil; }
    uint64_t infoOff = ReadLE64((const uint8_t *)head.bytes + 11);
    NSData *index = nil;
    for (int attempt = 0; attempt < 2 && !index; attempt++) {
        [fh seekToFileOffset:infoOff];
        NSData *flagData = [fh readDataOfLength:1];
        if (flagData.length < 1) break;
        uint8_t flag = ((const uint8_t *)flagData.bytes)[0];
        if (flag & 0x80) { // KirikiriZ extension header
            [fh readDataOfLength:8];
            NSData *offData = [fh readDataOfLength:8];
            if (offData.length < 8) break;
            infoOff = ReadLE64((const uint8_t *)offData.bytes);
            continue;
        }
        NSData *sizes = [fh readDataOfLength:16];
        if (sizes.length < 16) break;
        uint64_t compSize = ReadLE64((const uint8_t *)sizes.bytes);
        uint64_t origSize = ReadLE64((const uint8_t *)sizes.bytes + 8);
        NSData *raw = [fh readDataOfLength:(NSUInteger)compSize];
        if ((flag & 0x07) == 1) index = InflateData(raw, (NSUInteger)origSize);
        else if ((flag & 0x07) == 0) index = raw;
    }
    if (!index) { [fh closeFile]; return nil; }

    const uint8_t *p = (const uint8_t *)index.bytes;
    NSUInteger len = index.length, pos = 0;
    NSString *result = nil;
    while (pos + 12 <= len && !result) {
        uint64_t bodyLen = ReadLE64(p + pos + 4);
        const uint8_t *body = p + pos + 12;
        if (pos + 12 + bodyLen > len) break;
        if (memcmp(p + pos, "File", 4) == 0) {
            NSString *name = nil;
            NSMutableArray *segments = [NSMutableArray array];
            NSUInteger q = 0;
            while (q + 12 <= bodyLen) {
                uint64_t slen = ReadLE64(body + q + 4);
                const uint8_t *sbody = body + q + 12;
                if (q + 12 + slen > bodyLen) break;
                if (memcmp(body + q, "info", 4) == 0 && slen >= 22) {
                    uint16_t nlen = ReadLE16(sbody + 20);
                    name = [[NSString alloc] initWithBytes:sbody + 22
                                                    length:nlen * 2
                                                  encoding:NSUTF16LittleEndianStringEncoding];
                } else if (memcmp(body + q, "segm", 4) == 0) {
                    for (uint64_t off = 0; off + 28 <= slen; off += 28) {
                        [segments addObject:@[@(ReadLE32(sbody + off)),
                                              @(ReadLE64(sbody + off + 4)),
                                              @(ReadLE64(sbody + off + 12)),
                                              @(ReadLE64(sbody + off + 20))]];
                    }
                }
                q += 12 + (NSUInteger)slen;
            }
            if ([name isEqualToString:entryName]) {
                NSMutableData *out = [NSMutableData data];
                for (NSArray *seg in segments) {
                    uint32_t flags = [seg[0] unsignedIntValue];
                    uint64_t off = [seg[1] unsignedLongLongValue];
                    uint64_t orig = [seg[2] unsignedLongLongValue];
                    uint64_t arch = [seg[3] unsignedLongLongValue];
                    [fh seekToFileOffset:off];
                    NSData *raw = [fh readDataOfLength:(NSUInteger)arch];
                    NSData *chunk = (flags & 1) ? InflateData(raw, (NSUInteger)orig) : raw;
                    if (!chunk) { out = nil; break; }
                    [out appendData:chunk];
                }
                if (out) {
                    result = [[NSString alloc] initWithData:out
                                                   encoding:NSUTF16LittleEndianStringEncoding];
                    if ([result hasPrefix:@"\uFEFF"]) result = [result substringFromIndex:1];
                }
            }
        }
        pos += 12 + (NSUInteger)bodyLen;
    }
    [fh closeFile];
    return result;
}

static BOOL WriteScript(NSString *path, NSString *text)
{
    NSMutableData *data = [NSMutableData data];
    const uint8_t bom[2] = {0xFF, 0xFE};
    [data appendBytes:bom length:2];
    [data appendData:[text dataUsingEncoding:NSUTF16LittleEndianStringEncoding]];
    [[NSFileManager defaultManager] createDirectoryAtPath:[path stringByDeletingLastPathComponent]
                              withIntermediateDirectories:YES attributes:nil error:nil];
    return [data writeToFile:path atomically:YES];
}

// Replaces exactly one occurrence; logs and fails otherwise.
static NSString *ReplaceOnce(NSString *text, NSString *from, NSString *to, NSString *what)
{
    NSRange first = [text rangeOfString:from];
    if (first.location == NSNotFound) {
        ShellLog([NSString stringWithFormat:@"overlay patch not found: %@", what]);
        return nil;
    }
    NSRange rest = NSMakeRange(first.location + first.length,
                               text.length - first.location - first.length);
    if ([text rangeOfString:from options:0 range:rest].location != NSNotFound) {
        ShellLog([NSString stringWithFormat:@"overlay patch ambiguous: %@", what]);
        return nil;
    }
    return [text stringByReplacingCharactersInRange:first withString:to];
}

static NSString *MenuItemStubPrefix(void)
{
    return @"// iOS overlay: pure TJS MenuItem (engine has no native MenuItem)\n"
    "class MenuItem\n"
    "{\n"
    "\tvar window;\n"
    "\tvar caption;\n"
    "\tvar children = [];\n"
    "\tvar visible = true;\n"
    "\tvar enabled = true;\n"
    "\tvar _checked = false;\n"
    "\tvar parentItem = void;\n"
    "\tvar group = 0;\n"
    "\tvar radio = false;\n"
    "\tfunction MenuItem(window, caption)\n"
    "\t{\n"
    "\t\tthis.window = window;\n"
    "\t\tthis.caption = caption;\n"
    "\t}\n"
    "\tproperty checked\n"
    "\t{\n"
    "\t\tgetter { return _checked; }\n"
    "\t\tsetter(x)\n"
    "\t\t{\n"
    "\t\t\t_checked = x;\n"
    "\t\t\tif(x && radio && parentItem !== void)\n"
    "\t\t\t{\n"
    "\t\t\t\tvar ch = parentItem.children;\n"
    "\t\t\t\tfor(var i = 0; i < ch.count; i++)\n"
    "\t\t\t\t\tif(ch[i] !== this) ch[i]._checked = false;\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\t}\n"
    "\tfunction finalize() { children = []; }\n"
    "\tfunction add(child)\n"
    "\t{\n"
    "\t\tchild.parentItem = this;\n"
    "\t\tchildren.add(child);\n"
    "\t\treturn child;\n"
    "\t}\n"
    "\tfunction onClick() {}\n"
    "}\n\n"
    "// iOS overlay: integrated menu (game rclick items + window menu bar).\n"
    "// Two-finger tap posts a right click; the rightClickHook registered\n"
    "// in KAGWindow_createMenus routes it here instead of the plain\n"
    "// rclick menu. The menu tree is read live from the MenuItem objects\n"
    "// Menus.tjs built (caption/visible/enabled/checked/children), and\n"
    "// selecting a leaf calls its click() handler, exactly like the\n"
    "// Windows menu bar. Bookmark submenus (50 slots) page with the\n"
    "// footer buttons.\n"
    "class AmagamiMenuLayer extends Layer\n"
    "{\n"
    "\tvar win;\n"
    "\tvar stack = [];\n"
    "\tvar items = [];\n"
    "\tvar title = \"\";\n"
    "\tvar scroll = 0;\n"
    "\tvar panelX = 140;\n"
    "\tvar panelY = 24;\n"
    "\tvar panelW = 520;\n"
    "\tvar panelH = 552;\n"
    "\tvar rowH = 40;\n"
    "\tvar headH = 46;\n"
    "\tvar footH = 46;\n"
    "\tvar refreshTimer;\n"
    "\tvar confirmItem;\n"
    "\tvar confirmStore = false;\n"
    "\n"
    "\tfunction AmagamiMenuLayer(win)\n"
    "\t{\n"
    "\t\tsuper.Layer(win, win.primaryLayer);\n"
    "\t\tthis.win = win;\n"
    "\t\tname = \"amagami menu\";\n"
    "\t\tsetImageSize(800, 600);\n"
    "\t\tsetSizeToImageSize();\n"
    "\t\tsetPos(0, 0);\n"
    "\t\tabsolute = 3000000;\n"
    "\t\thitType = htMask;\n"
    "\t\thitThreshold = 0;\n"
    "\t\tfocusable = false;\n"
    "\t\tfont.face = \"Pyeojin Gothic\";\n"
    "\t\tfont.height = 24;\n"
    "\t\tfont.bold = false;\n"
    "\t\tvisible = false;\n"
    "\t\t// Opened during voice/text (conductor running, inStable\n"
    "\t\t// false) most items start disabled; refresh while visible\n"
    "\t\t// so they enable once the click wait is reached.\n"
    "\t\trefreshTimer = new Timer(function() { refreshItems(); } incontextof this, \"\");\n"
    "\t\trefreshTimer.interval = 500;\n"
    "\t\trefreshTimer.enabled = false;\n"
    "\t}\n"
    "\n"
    "\tfunction finalize()\n"
    "\t{\n"
    "\t\tsuper.finalize(...);\n"
    "\t}\n"
    "\n"
    "\tfunction pageRows()\n"
    "\t{\n"
    "\t\treturn int((panelH - headH - footH) / rowH);\n"
    "\t}\n"
    "\n"
    "\tfunction open()\n"
    "\t{\n"
    "\t\twin.setBookMarkMenuCaptions();\n"
    "\t\twin.setMenuAccessibleAll();\n"
    "\t\tstack = [];\n"
    "\t\tconfirmItem = void;\n"
    "\t\tshowItems(\"메뉴\", global.__amagamiRootItems(win));\n"
    "\t\t// Reassert parent/order every open: scene changes\n"
    "\t\t// (flashback vignette, transitions, history) must\n"
    "\t\t// never leave the menu behind another layer or on\n"
    "\t\t// a stale parent, which looks exactly like the menu\n"
    "\t\t// not opening in some scenes.\n"
    "\t\tparent = win.primaryLayer;\n"
    "\t\tabsolute = 3000000;\n"
    "\t\tvisible = true;\n"
    "\t\tbringToFront();\n"
    "\t\tDebug.message(\"[amagami] integrated menu visible=\" +\n"
    "\t\t\tvisible + \" parent=\" + parent.name);\n"
    "\t\trefreshTimer.enabled = true;\n"
    "\t}\n"
    "\n"
    "\tfunction refreshItems()\n"
    "\t{\n"
    "\t\tif(!visible) return;\n"
    "\t\twin.setBookMarkMenuCaptions();\n"
    "\t\tfor(var i = 0; i < items.count; i++)\n"
    "\t\t{\n"
    "\t\t\tvar it = items[i];\n"
    "\t\t\tif(it.item !== void && !it.header)\n"
    "\t\t\t{\n"
    "\t\t\t\tit.caption = global.__amagamiCleanCaption(it.item.caption);\n"
    "\t\t\t\tit.enabled = typeof it.item.enabled == \"undefined\" || it.item.enabled;\n"
    "\t\t\t\tit.checked = typeof it.item.checked != \"undefined\" && it.item.checked;\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\t\tdraw();\n"
    "\t}\n"
    "\n"
    "\tfunction closeMenu()\n"
    "\t{\n"
    "\t\t// Stamp the toggle guard so the duplicate right-click\n"
    "\t\t// route (window vs hit layer) cannot reopen the menu\n"
    "\t\t// the other route just closed.\n"
    "\t\tglobal.__amagamiMenuToggleTick = System.getTickCount();\n"
    "\t\tDebug.message(\"[amagami] integrated menu close\");\n"
    "\t\tvisible = false;\n"
    "\t\trefreshTimer.enabled = false;\n"
    "\t\tconfirmItem = void;\n"
    "\t\tstack = [];\n"
    "\t\titems = [];\n"
    "\t}\n"
    "\n"
    "\tfunction showItems(t, list)\n"
    "\t{\n"
    "\t\ttitle = t;\n"
    "\t\titems = list;\n"
    "\t\tscroll = 0;\n"
    "\t\tdraw();\n"
    "\t}\n"
    "\n"
    "\tfunction fitText(text, maxW)\n"
    "\t{\n"
    "\t\tvar t = string text;\n"
    "\t\tif(font.getTextWidth(t) <= maxW) return t;\n"
    "\t\twhile(t.length > 0 &&\n"
    "\t\t\tfont.getTextWidth(t + \"…\") > maxW)\n"
    "\t\t\tt = t.substring(0, t.length - 1);\n"
    "\t\treturn t + \"…\";\n"
    "\t}\n"
    "\n"
    "\tfunction draw()\n"
    "\t{\n"
    "\t\tfillRect(0, 0, 800, 600, 0x99000000);\n"
    "\t\tfillRect(panelX, panelY, panelW, panelH, 0xf21c1c22);\n"
    "\t\tfillRect(panelX, panelY, panelW, headH, 0xff2e2e3a);\n"
    "\t\tdrawText(panelX + 20, panelY + 10,\n"
    "\t\t\tfitText(title, panelW - 40), 0xffffff, 255, true);\n"
    "\t\tvar rows = pageRows();\n"
    "\t\tfor(var i = 0; i < rows; i++)\n"
    "\t\t{\n"
    "\t\t\tvar idx = scroll + i;\n"
    "\t\t\tif(idx >= items.count) break;\n"
    "\t\t\tvar it = items[idx];\n"
    "\t\t\tvar y = panelY + headH + i * rowH;\n"
    "\t\t\tif(it.header)\n"
    "\t\t\t{\n"
    "\t\t\t\tfillRect(panelX, y, panelW, rowH, 0xff333344);\n"
    "\t\t\t\tdrawText(panelX + 16, y + 8,\n"
    "\t\t\t\t\tfitText(it.caption, panelW - 32),\n"
    "\t\t\t\t\t0xffd76a, 255, true);\n"
    "\t\t\t}\n"
    "\t\t\telse if(it.caption == \"-\")\n"
    "\t\t\t{\n"
    "\t\t\t\tfillRect(panelX + 16, y + rowH / 2 - 1,\n"
    "\t\t\t\t\tpanelW - 32, 2, 0xff555566);\n"
    "\t\t\t}\n"
    "\t\t\telse\n"
    "\t\t\t{\n"
    "\t\t\t\tif(i % 2 == 0)\n"
    "\t\t\t\t\tfillRect(panelX, y, panelW, rowH, 0xff23232c);\n"
    "\t\t\t\tvar col = it.enabled ? 0xffffff : 0x777788;\n"
    "\t\t\t\tvar cap = (it.checked ? \"* \" : \"   \") + it.caption +\n"
    "\t\t\t\t\t(it.hasChildren ? \"  >\" : \"\");\n"
    "\t\t\t\tdrawText(panelX + 20, y + 8,\n"
    "\t\t\t\t\tfitText(cap, panelW - 40), col, 255, true);\n"
    "\t\t\t}\n"
    "\t\t}\n"
    "\t\tvar fy = panelY + panelH - footH;\n"
    "\t\tfillRect(panelX, fy, panelW, footH, 0xff2e2e3a);\n"
    "\t\tif(stack.count > 0)\n"
    "\t\t\tdrawText(panelX + 20, fy + 10, \"< 뒤로\",\n"
    "\t\t\t\t0xffffff, 255, true);\n"
    "\t\tif(items.count > rows)\n"
    "\t\t{\n"
    "\t\t\tvar last = scroll + rows;\n"
    "\t\t\tif(last > items.count) last = items.count;\n"
    "\t\t\tdrawText(panelX + 150, fy + 10,\n"
    "\t\t\t\t(scroll + 1) + \"-\" + last + \" / \" +\n"
    "\t\t\t\titems.count + \"    ^  v\",\n"
    "\t\t\t\t0xccccdd, 255, true);\n"
    "\t\t}\n"
    "\t\tdrawText(panelX + panelW - 70, fy + 10, \"닫기\",\n"
    "\t\t\t0xffffff, 255, true);\n"
    "\t}\n"
    "\n"
    "\tfunction scrollUp()\n"
    "\t{\n"
    "\t\tscroll -= pageRows();\n"
    "\t\tif(scroll < 0) scroll = 0;\n"
    "\t\tdraw();\n"
    "\t}\n"
    "\n"
    "\tfunction scrollDown()\n"
    "\t{\n"
    "\t\tvar m = items.count - pageRows();\n"
    "\t\tif(m < 0) m = 0;\n"
    "\t\tscroll += pageRows();\n"
    "\t\tif(scroll > m) scroll = m;\n"
    "\t\tdraw();\n"
    "\t}\n"
    "\n"
    "\tfunction onMouseWheel(shift, delta, x, y)\n"
    "\t{\n"
    "\t\tif(delta > 0) scrollUp(); else scrollDown();\n"
    "\t}\n"
    "\n"
    "\tfunction onMouseDown(x, y, button, shift)\n"
    "\t{\n"
    "\t\tif(button == mbRight)\n"
    "\t\t{\n"
    "\t\t\t// The window onMouseDown route opens this menu\n"
    "\t\t\t// before the draw device hit-tests layers for the\n"
    "\t\t\t// same click, so the opening right click lands\n"
    "\t\t\t// here too and would close it instantly (build #53:\n"
    "\t\t\t// every two-finger tap logged \"open\" yet nothing\n"
    "\t\t\t// stayed visible during dialogue). Ignore a right\n"
    "\t\t\t// click arriving right after the toggle; a genuine\n"
    "\t\t\t// close tap goes through the window route first.\n"
    "\t\t\tif(typeof global.__amagamiMenuToggleTick != \"undefined\" &&\n"
    "\t\t\t\tSystem.getTickCount() -\n"
    "\t\t\t\t\tglobal.__amagamiMenuToggleTick < 150)\n"
    "\t\t\t\treturn;\n"
    "\t\t\tcloseMenu();\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(button != mbLeft) return;\n"
    "\t\tif(x < panelX || x >= panelX + panelW ||\n"
    "\t\t\ty < panelY || y >= panelY + panelH)\n"
    "\t\t{\n"
    "\t\t\tcloseMenu();\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tvar fy = panelY + panelH - footH;\n"
    "\t\tif(y >= fy)\n"
    "\t\t{\n"
    "\t\t\tif(x >= panelX + panelW - 100)\n"
    "\t\t\t\tcloseMenu();\n"
    "\t\t\telse if(x < panelX + 120 && stack.count > 0)\n"
    "\t\t\t{\n"
    "\t\t\t\tvar prev = stack[stack.count - 1];\n"
    "\t\t\t\tstack.erase(stack.count - 1);\n"
    "\t\t\t\ttitle = prev.title;\n"
    "\t\t\t\titems = prev.items;\n"
    "\t\t\t\tscroll = prev.scroll;\n"
    "\t\t\t\tdraw();\n"
    "\t\t\t}\n"
    "\t\t\telse if(x < panelX + panelW / 2)\n"
    "\t\t\t\tscrollUp();\n"
    "\t\t\telse\n"
    "\t\t\t\tscrollDown();\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(y < panelY + headH) return;\n"
    "\t\tvar idx = scroll + int((y - panelY - headH) / rowH);\n"
    "\t\tif(idx < 0 || idx >= items.count) return;\n"
    "\t\tvar it = items[idx];\n"
    "\t\tif(it.header || it.caption == \"-\" || !it.enabled) return;\n"
    "\t\tif(it.hasChildren)\n"
    "\t\t{\n"
    "\t\t\tstack.add(%[title: title, items: items, scroll: scroll]);\n"
    "\t\t\tshowItems(it.caption,\n"
    "\t\t\t\tglobal.__amagamiChildItems(it.item));\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(it.action == \"confirmYes\")\n"
    "\t\t{\n"
    "\t\t\tvar bm = confirmItem;\n"
    "\t\t\tvar store = confirmStore;\n"
    "\t\t\tcloseMenu();\n"
    "\t\t\t// Direct save/load: the original handlers ask via\n"
    "\t\t\t// myaskYesNo, a separate modal Window that does not\n"
    "\t\t\t// present usable on iOS, so saving silently failed.\n"
    "\t\t\tvar ok = store ? win.saveBookMark(bm.bmNum)\n"
    "\t\t\t\t: win.loadBookMark(bm.bmNum);\n"
    "\t\t\tDebug.message(\"[amagami] bookmark \" +\n"
    "\t\t\t\t(store ? \"save \" : \"load \") + bm.bmNum +\n"
    "\t\t\t\t\" -> \" + ok);\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(it.action == \"confirmNo\")\n"
    "\t\t{\n"
    "\t\t\tconfirmItem = void;\n"
    "\t\t\tvar prev2 = stack[stack.count - 1];\n"
    "\t\t\tstack.erase(stack.count - 1);\n"
    "\t\t\ttitle = prev2.title;\n"
    "\t\t\titems = prev2.items;\n"
    "\t\t\tscroll = prev2.scroll;\n"
    "\t\t\tdraw();\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(it.action == \"exitYes\")\n"
    "\t\t{\n"
    "\t\t\tcloseMenu();\n"
    "\t\t\t// shutdown() skips the askOnClose modal Window\n"
    "\t\t\t// (myaskYesNo), which cannot be created on iOS:\n"
    "\t\t\t// only one SDL window per display.\n"
    "\t\t\tDebug.message(\"[amagami] exit confirmed\");\n"
    "\t\t\twin.shutdown();\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(it.item !== void &&\n"
    "\t\t\ttypeof win.exitMenuItem != \"undefined\" &&\n"
    "\t\t\tit.item === win.exitMenuItem)\n"
    "\t\t{\n"
    "\t\t\tstack.add(%[title: title, items: items, scroll: scroll]);\n"
    "\t\t\tshowItems(\"종료 확인\", [\n"
    "\t\t\t\t%[caption: \"종료하시겠습니까？\",\n"
    "\t\t\t\t\titem: void, enabled: false, checked: false,\n"
    "\t\t\t\t\thasChildren: false, header: true, action: \"\"],\n"
    "\t\t\t\t%[caption: \"예\", item: void, enabled: true,\n"
    "\t\t\t\t\tchecked: false, hasChildren: false,\n"
    "\t\t\t\t\theader: false, action: \"exitYes\"],\n"
    "\t\t\t\t%[caption: \"아니오\", item: void, enabled: true,\n"
    "\t\t\t\t\tchecked: false, hasChildren: false,\n"
    "\t\t\t\t\theader: false, action: \"confirmNo\"]\n"
    "\t\t\t]);\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(it.item !== void &&\n"
    "\t\t\t((typeof win.helpAboutMenuItem != \"undefined\" &&\n"
    "\t\t\t\tit.item === win.helpAboutMenuItem) ||\n"
    "\t\t\t (typeof win.chChangeFontMenuItem != \"undefined\" &&\n"
    "\t\t\t\tit.item === win.chChangeFontMenuItem)))\n"
    "\t\t{\n"
    "\t\t\t// About/font dialogs are separate Windows too;\n"
    "\t\t\t// show a note in-menu instead of crashing.\n"
    "\t\t\tstack.add(%[title: title, items: items, scroll: scroll]);\n"
    "\t\t\tshowItems(it.caption, [\n"
    "\t\t\t\t%[caption: \"아마가미 조금 오마케극장 iOS\",\n"
    "\t\t\t\t\titem: void, enabled: false, checked: false,\n"
    "\t\t\t\t\thasChildren: false, header: true, action: \"\"]\n"
    "\t\t\t]);\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tif(it.item !== void &&\n"
    "\t\t\ttypeof it.item.bmNum != \"undefined\")\n"
    "\t\t{\n"
    "\t\t\tconfirmItem = it.item;\n"
    "\t\t\tconfirmStore = typeof win.storeMenu != \"undefined\" &&\n"
    "\t\t\t\tit.item.parentItem === win.storeMenu;\n"
    "\t\t\tstack.add(%[title: title, items: items, scroll: scroll]);\n"
    "\t\t\tshowItems((confirmStore ? \"저장\" : \"불러오기\") +\n"
    "\t\t\t\t\" 확인\", [\n"
    "\t\t\t\t%[caption: \"북마크 \" + (it.item.bmNum + 1) +\n"
    "\t\t\t\t\t(confirmStore ? \"에 저장할까?\" : \"을 불러올까?\"),\n"
    "\t\t\t\t\titem: void, enabled: false, checked: false,\n"
    "\t\t\t\t\thasChildren: false, header: true, action: \"\"],\n"
    "\t\t\t\t%[caption: \"예\", item: void, enabled: true,\n"
    "\t\t\t\t\tchecked: false, hasChildren: false,\n"
    "\t\t\t\t\theader: false, action: \"confirmYes\"],\n"
    "\t\t\t\t%[caption: \"아니오\", item: void, enabled: true,\n"
    "\t\t\t\t\tchecked: false, hasChildren: false,\n"
    "\t\t\t\t\theader: false, action: \"confirmNo\"]\n"
    "\t\t\t]);\n"
    "\t\t\treturn;\n"
    "\t\t}\n"
    "\t\tcloseMenu();\n"
    "\t\tif(it.action == \"rclick\")\n"
    "\t\t{\n"
    "\t\t\t// Open the game's own right-click menu; bypass this\n"
    "\t\t\t// hook once so onPrimaryRightClick runs normally.\n"
    "\t\t\tglobal.__amagamiBypassMenu = true;\n"
    "\t\t\twin.onPrimaryRightClick();\n"
    "\t\t}\n"
    "\t\telse if(it.item !== void)\n"
    "\t\t{\n"
    "\t\t\tit.item.click();\n"
    "\t\t}\n"
    "\t}\n"
    "}\n"
    "\n"
    "function __amagamiCleanCaption(c)\n"
    "{\n"
    "\tvar s = string c;\n"
    "\tvar p = s.indexOf(\"(&\");\n"
    "\tif(p != -1) s = s.substring(0, p);\n"
    "\tp = s.indexOf(\"\\t\");\n"
    "\tif(p != -1) s = s.substring(0, p);\n"
    "\tvar out = \"\";\n"
    "\tfor(var i = 0; i < s.length; i++)\n"
    "\t{\n"
    "\t\tif(s[i] != \"&\") out += s[i];\n"
    "\t}\n"
    "\treturn out;\n"
    "}\n"
    "\n"
    "function __amagamiWrap(item)\n"
    "{\n"
    "\tvar has = false;\n"
    "\tif(typeof item.children != \"undefined\")\n"
    "\t{\n"
    "\t\tfor(var i = 0; i < item.children.count; i++)\n"
    "\t\t\tif(item.children[i].visible) has = true;\n"
    "\t}\n"
    "\treturn %[\n"
    "\t\tcaption: __amagamiCleanCaption(item.caption),\n"
    "\t\titem: item,\n"
    "\t\tenabled: typeof item.enabled == \"undefined\" || item.enabled,\n"
    "\t\tchecked: typeof item.checked != \"undefined\" && item.checked,\n"
    "\t\thasChildren: has,\n"
    "\t\theader: false,\n"
    "\t\taction: \"\"\n"
    "\t];\n"
    "}\n"
    "\n"
    "function __amagamiChildItems(item)\n"
    "{\n"
    "\tvar list = [];\n"
    "\tfor(var i = 0; i < item.children.count; i++)\n"
    "\t\tif(item.children[i].visible)\n"
    "\t\t\tlist.add(__amagamiWrap(item.children[i]));\n"
    "\treturn list;\n"
    "}\n"
    "\n"
    "function __amagamiHeader(caption)\n"
    "{\n"
    "\treturn %[caption: caption, item: void, enabled: false,\n"
    "\t\tchecked: false, hasChildren: false, header: true,\n"
    "\t\taction: \"\"];\n"
    "}\n"
    "\n"
    "function __amagamiRootItems(win)\n"
    "{\n"
    "\tvar list = [];\n"
    "\tlist.add(__amagamiHeader(\"게임 메뉴\"));\n"
    "\tlist.add(%[caption: \"우클릭 메뉴 표시\", item: void,\n"
    "\t\tenabled: true, checked: false, hasChildren: false,\n"
    "\t\theader: false, action: \"rclick\"]);\n"
    "\tif(typeof win.showHistoryMenuItem != \"undefined\" &&\n"
    "\t\twin.showHistoryMenuItem.visible)\n"
    "\t\tlist.add(__amagamiWrap(win.showHistoryMenuItem));\n"
    "\tif(typeof win.exitMenuItem != \"undefined\" &&\n"
    "\t\twin.exitMenuItem.visible)\n"
    "\t\tlist.add(__amagamiWrap(win.exitMenuItem));\n"
    "\tlist.add(__amagamiHeader(\"시스템 메뉴\"));\n"
    "\tfor(var i = 0; i < win.menu.children.count; i++)\n"
    "\t\tif(win.menu.children[i].visible)\n"
    "\t\t\tlist.add(__amagamiWrap(win.menu.children[i]));\n"
    "\treturn list;\n"
    "}\n"
    "\n"
    "function __amagamiToggleMenu(win)\n"
    "{\n"
    "\tif(typeof global.__amagamiBypassMenu != \"undefined\" &&\n"
    "\t\tglobal.__amagamiBypassMenu)\n"
    "\t{\n"
    "\t\tglobal.__amagamiBypassMenu = false;\n"
    "\t\treturn false;\n"
    "\t}\n"
    "\t// The same right click now arrives twice: once via the\n"
    "\t// window onMouseDown overlay (hit-test independent, so it\n"
    "\t// works over flashback/effect layers and during any\n"
    "\t// dialogue) and once via the hit layer forwarding to\n"
    "\t// onPrimaryRightClick. Swallow the duplicate.\n"
    "\tvar now = System.getTickCount();\n"
    "\tif(typeof global.__amagamiMenuToggleTick != \"undefined\" &&\n"
    "\t\tnow - global.__amagamiMenuToggleTick < 120)\n"
    "\t\treturn true;\n"
    "\tglobal.__amagamiMenuToggleTick = now;\n"
    "\t// A pending long-press rclick must not pop up over the\n"
    "\t// integrated menu the user just asked for.\n"
    "\tif(typeof global.__amagamiRclickTimer != \"undefined\" &&\n"
    "\t\tglobal.__amagamiRclickTimer !== void)\n"
    "\t\tglobal.__amagamiRclickTimer.enabled = false;\n"
    "\tglobal.__amagamiRclickPendingWin = void;\n"
    "\tif(typeof global.__amagamiMenuLayer == \"undefined\" ||\n"
    "\t\tglobal.__amagamiMenuLayer === void)\n"
    "\t\tglobal.__amagamiMenuLayer = new AmagamiMenuLayer(win);\n"
    "\tvar layer = global.__amagamiMenuLayer;\n"
    "\tif(layer.visible)\n"
    "\t\tlayer.closeMenu();\n"
    "\telse\n"
    "\t{\n"
    "\t\tDebug.message(\"[amagami] integrated menu open inStable=\" + win.inStable);\n"
    "\t\tlayer.open();\n"
    "\t}\n"
    "\treturn true;\n"
    "}\n"
    "\n"
    "// One-finger 3s long press: the engine posts a right click\n"
    "// carrying ssAlt, routed here from the window onMouseDown\n"
    "// overlay (hit-test independent, like the integrated menu).\n"
    "// This opens the game's own rclick menu instead.\n"
    "// onPrimaryRightClick only calls the rclick subroutine while\n"
    "// inStable (click wait; voice may still be playing), so if\n"
    "// the conductor is still running, poll until it settles and\n"
    "// open then. The held left down was cancelled in the engine,\n"
    "// so waiting here neither advances dialogue nor skips.\n"
    "function __amagamiTryOpenRclick(win)\n"
    "{\n"
    "\tif(typeof win.rightClickEnabled != \"undefined\" &&\n"
    "\t\t!win.rightClickEnabled)\n"
    "\t\treturn true;\n"
    "\tif(win.usingExtraConductor) return true;\n"
    "\tif(!win.inStable) return false;\n"
    "\tif(typeof global.__amagamiMenuLayer != \"undefined\" &&\n"
    "\t\tglobal.__amagamiMenuLayer !== void &&\n"
    "\t\tglobal.__amagamiMenuLayer.visible)\n"
    "\t\tglobal.__amagamiMenuLayer.closeMenu();\n"
    "\tDebug.message(\"[amagami] rclick menu open inStable=\" + win.inStable);\n"
    "\tglobal.__amagamiBypassMenu = true;\n"
    "\twin.onPrimaryRightClick();\n"
    "\treturn true;\n"
    "}\n"
    "\n"
    "function __amagamiOpenRclickMenu(win)\n"
    "{\n"
    "\t// Stamp the toggle guard first: the same right click also\n"
    "\t// arrives via the hit layer -> onPrimaryRightClick ->\n"
    "\t// rightClickHook, and that duplicate must be swallowed\n"
    "\t// instead of toggling the integrated menu.\n"
    "\tglobal.__amagamiMenuToggleTick = System.getTickCount();\n"
    "\tif(__amagamiTryOpenRclick(win)) return true;\n"
    "\tDebug.message(\"[amagami] rclick menu pending inStable=\" + win.inStable);\n"
    "\tglobal.__amagamiRclickPendingWin = win;\n"
    "\tglobal.__amagamiRclickPendingTick = System.getTickCount();\n"
    "\tif(typeof global.__amagamiRclickTimer == \"undefined\" ||\n"
    "\t\tglobal.__amagamiRclickTimer === void)\n"
    "\t{\n"
    "\t\tglobal.__amagamiRclickTimer = new Timer(function() {\n"
    "\t\t\tvar w = global.__amagamiRclickPendingWin;\n"
    "\t\t\tif(w === void || __amagamiTryOpenRclick(w) ||\n"
    "\t\t\t\tSystem.getTickCount() -\n"
    "\t\t\t\t\tglobal.__amagamiRclickPendingTick > 15000)\n"
    "\t\t\t{\n"
    "\t\t\t\tglobal.__amagamiRclickTimer.enabled = false;\n"
    "\t\t\t\tglobal.__amagamiRclickPendingWin = void;\n"
    "\t\t\t}\n"
    "\t\t}, \"\");\n"
    "\t\tglobal.__amagamiRclickTimer.interval = 100;\n"
    "\t}\n"
    "\tglobal.__amagamiRclickTimer.enabled = true;\n"
    "\treturn true;\n"
    "}\n"
    "\n";
}

static BOOL GenerateOverlay(NSString *gameFolder, NSString *projectPath)
{
    NSString *xp3 = [gameFolder stringByAppendingPathComponent:@"data.xp3"];

    NSString *startup = ExtractXP3Script(xp3, @"startup.tjs");
    if (!startup) { ShellLog(@"startup.tjs extract failed"); return NO; }
    startup = ReplaceOnce(startup, @".getArgument(\"-debugwin\") != \"no\"", @"false",
                          @"startup debugwin");
    if (!startup) return NO;
    startup = ReplaceOnce(startup, @"Scripts.execStorage(\"system/Initialize.tjs\");",
                          @"try { Font.addFont(System.exePath + \"font.ttf\"); }\n"
                          "catch (e) { Debug.message(\"[amagami] Font.addFont failed: \" + e.message); }\n"
                          "var _xp3 = System.exePath + \"data.xp3>\";\n"
                          "Storages.addAutoPath(_xp3);\n"
                          "Storages.addAutoPath(_xp3 + \"system/\");\n"
                          "Storages.addAutoPath(_xp3 + \"scenario/\");\n"
                          "Storages.addAutoPath(_xp3 + \"bgimage/\");\n"
                          "Storages.addAutoPath(_xp3 + \"image/\");\n"
                          "Storages.addAutoPath(_xp3 + \"rule/\");\n"
                          "Storages.addAutoPath(_xp3 + \"sys_graphic/\");\n"
                          "var _fg = [\"01TUK\",\"02RIH\",\"03CAO\",\"04SAE\",\"05AII\",\"06HAR\",\"07MIY\",\"08RIS\",\"09UME\",\"10MAY\",\"11KAN\",\"12MAN\",\"13KAO\",\"14AYU\",\"15YUK\"];\n"
                          "for(var _i = 0; _i < _fg.count; _i++) Storages.addAutoPath(_xp3 + \"fgimage/\" + _fg[_i] + \"/\");\n"
                          "Scripts.execStorage(\"system/Initialize.tjs\");",
                          @"startup font");
    if (!startup) return NO;
    if (!WriteScript([projectPath stringByAppendingPathComponent:@"startup.tjs"], startup))
        return NO;

    NSString *config = ExtractXP3Script(xp3, @"system/Config.tjs");
    if (!config) { ShellLog(@"Config.tjs extract failed"); return NO; }
    config = ReplaceOnce(config, @";userFace = \"ＭＳ Ｐゴシック\";",
                         @";userFace = \"Pyeojin Gothic\";", @"config userFace");
    if (!config) return NO;
    config = ReplaceOnce(config, @";fontName = \"ＭＳ Ｐゴシック\";",
                         @";fontName = \"Pyeojin Gothic\";", @"config fontName");
    if (!config) return NO;
    config = ReplaceOnce(config, @";menu.visible = true;", @";menu.visible = false;",
                         @"config menu.visible");
    if (!config) return NO;
    config = ReplaceOnce(config, @";saveDataLocation = \"amgm_TG_save\";",
                         // System.dataPath is "file://./var/.../Amagami0make"
                         // with NO trailing slash, so the slash must be
                         // explicit or saves land in a nonexistent
                         // "Amagami0makeamgm_TG_save" folder.
                         @";saveDataLocation = System.dataPath + \"/amgm_TG_save\";",
                         @"config saveDataLocation");
    if (!config) return NO;
    if (!WriteScript([projectPath stringByAppendingPathComponent:@"system/Config.tjs"], config))
        return NO;

    NSString *menus = ExtractXP3Script(xp3, @"system/Menus.tjs");
    if (!menus) { ShellLog(@"Menus.tjs extract failed"); return NO; }
    menus = ReplaceOnce(menus, @"menu.add(this.systemMenu",
                        @"this.menu = new MenuItem(this, \"\");\n"
                        "\tthis.rightClickHook.add(function() { return global.__amagamiToggleMenu(this); } incontextof this);\n"
                        "\tmenu.add(this.systemMenu",
                        @"menus root");
    if (!menus) return NO;
    menus = [MenuItemStubPrefix() stringByAppendingString:menus];
    if (!WriteScript([projectPath stringByAppendingPathComponent:@"system/Menus.tjs"], menus))
        return NO;

    // Window-level right click: the native window posts onMouseDown
    // for every mouse down before the draw device hit-tests layers,
    // so routing mbRight here opens the integrated menu in every
    // state. Layer forwarding alone missed taps landing on plain
    // effect/flashback layers (white vignette) that never call
    // onPrimaryRightClick, e.g. flashback scenes and some dialogue.
    NSString *mainWindow = ExtractXP3Script(xp3, @"system/MainWindow.tjs");
    if (mainWindow) {
        mainWindow = [mainWindow stringByReplacingOccurrencesOfString:@"\r\n" withString:@"\n"];
        NSString *patched = ReplaceOnce(mainWindow,
            @"\tfunction onMouseDown(x, y)\n"
            "\t{\n"
            "\t\tlastMouseDownX = x;\n"
            "\t\tlastMouseDownY = y;\n"
            "\t\tsuper.onMouseDown(...);\n"
            "\t}\n",
            @"\tfunction onMouseDown(x, y, button, shift)\n"
            "\t{\n"
            "\t\tlastMouseDownX = x;\n"
            "\t\tlastMouseDownY = y;\n"
            "\t\tif(button == mbRight && (shift & ssAlt) &&\n"
            "\t\t\ttypeof global.__amagamiOpenRclickMenu != \"undefined\")\n"
            "\t\t\tglobal.__amagamiOpenRclickMenu(this);\n"
            "\t\telse if(button == mbRight &&\n"
            "\t\t\ttypeof global.__amagamiToggleMenu != \"undefined\")\n"
            "\t\t\tglobal.__amagamiToggleMenu(this);\n"
            "\t\tsuper.onMouseDown(...);\n"
            "\t}\n",
            @"mainwindow right click menu");
        // Exact bookmark position: KAG only calls storeFlags() when a
        // savable label is passed, so pcflags (and the conductor line
        // inside it) still points at that label's start when the user
        // saves mid-scene; loading then replays from the label start
        // instead of the save point. Refresh the flags at save time
        // while stable (click wait) so the conductor's current
        // storage/line and layer state are what gets written.
        if (patched)
            patched = ReplaceOnce(patched,
                @"\tfunction saveBookMark(num, savehist = true)\n"
                "\t{\n"
                "\t\t// 栞番号 num に栞を保存する\n"
                "\t\tif(readOnlyMode) return false;\n"
                "\t\tif(bookMarkProtectedStates[num]) return false;\n",
                @"\tfunction saveBookMark(num, savehist = true)\n"
                "\t{\n"
                "\t\t// 栞番号 num に栞を保存する\n"
                "\t\tif(readOnlyMode) return false;\n"
                "\t\tif(bookMarkProtectedStates[num]) return false;\n"
                "\t\tif(inStable && !usingExtraConductor)\n"
                "\t\t{\n"
                "\t\t\tstoreFlags();\n"
                "\t\t\tDebug.message(\"[amagami] bookmark storeFlags at \" +\n"
                "\t\t\t\tmainConductor.curStorage + \" line \" +\n"
                "\t\t\t\tmainConductor.curLine);\n"
                "\t\t}\n",
                @"mainwindow exact bookmark");
        if (patched &&
            WriteScript([projectPath stringByAppendingPathComponent:@"system/MainWindow.tjs"], patched))
            ShellLog(@"mainwindow overlay generated");
        else
            ShellLog(@"mainwindow overlay skipped");
    } else {
        ShellLog(@"MainWindow.tjs extract failed, overlay skipped");
    }

    // myaskYesNo creates a second Window, impossible on iOS
    // ("Only one window allowed per display"). The integrated menu
    // asks for confirmation itself before exit/bookmark actions;
    // remaining callers (rclick menu exit/return-to-menu, keyboard
    // bookmark) proceed immediately instead of crashing.
    NSString *yesNo = ExtractXP3Script(xp3, @"system/MyYesNoDialog.tjs");
    if (yesNo) {
        yesNo = [yesNo stringByReplacingOccurrencesOfString:@"\r\n" withString:@"\n"];
        NSString *patched = ReplaceOnce(yesNo,
            @"function myaskYesNo(message, caption = \"確認\",sd)\n"
            "{\n"
            "\tvar win = new MyYesNoDialogWindow(message, caption,sd);",
            @"function myaskYesNo(message, caption = \"確認\",sd)\n"
            "{\n"
            "\tDebug.message(\"[amagami] myaskYesNo bypass: \" + message);\n"
            "\treturn true;\n"
            "\tvar win = new MyYesNoDialogWindow(message, caption,sd);",
            @"myyesno bypass");
        if (patched &&
            WriteScript([projectPath stringByAppendingPathComponent:@"system/MyYesNoDialog.tjs"], patched))
            ShellLog(@"myyesno overlay generated");
        else
            ShellLog(@"myyesno overlay skipped");
    } else {
        ShellLog(@"MyYesNoDialog.tjs extract failed, overlay skipped");
    }

    // Two-tap selection for the main-menu guide buttons (the EX character
    // buttons and the left-hand menu buttons in scenario/menu.ks, plus
    // the same-style omake buttons via wintext_omake). Those are the only
    // buttons whose onenter shows guide text via a wintext* function;
    // on a touch screen the first tap both enters
    // (showing the guide) and clicks, so the guide is never readable.
    // Suppress the click on the first tap of such a button and only
    // confirm on a second tap of the same button. Leaving the button
    // (tapping elsewhere or another button) disarms it, so switching
    // buttons always shows the new guide first. Buttons without a
    // wintext onenter (guide-change arrows, every other screen) keep
    // their original one-tap behaviour.
    NSString *messageLayer = ExtractXP3Script(xp3, @"system/MessageLayer.tjs");
    if (!messageLayer) { ShellLog(@"MessageLayer.tjs extract failed"); return NO; }
    messageLayer = [messageLayer stringByReplacingOccurrencesOfString:@"\r\n" withString:@"\n"];
    messageLayer = ReplaceOnce(messageLayer,
        @"\tfunction onMouseUp(x, y, button, shift)\n"
        "\t{\n"
        "\t\tif(enabled && button == mbLeft) parent.onButtonClick(linkNum);",
        @"\tfunction onMouseUp(x, y, button, shift)\n"
        "\t{\n"
        "\t\tif(enabled && button == mbLeft)\n"
        "\t\t{\n"
        "\t\t\tif(typeof onenter == \"String\" && onenter.indexOf(\"wintext\") != -1 &&\n"
        "\t\t\t\t(typeof global.__amagamiArmedGuideButton == \"undefined\" ||\n"
        "\t\t\t\t global.__amagamiArmedGuideButton !== this))\n"
        "\t\t\t{\n"
        "\t\t\t\tglobal.__amagamiArmedGuideButton = this;\n"
        "\t\t\t}\n"
        "\t\t\telse\n"
        "\t\t\t{\n"
        "\t\t\t\tglobal.__amagamiArmedGuideButton = 0;\n"
        "\t\t\t\tparent.onButtonClick(linkNum);\n"
        "\t\t\t}\n"
        "\t\t}",
        @"messagelayer two-tap click");
    if (!messageLayer) { ShellLog(@"two-tap overlay skipped"); goto overlayDone; }
    messageLayer = ReplaceOnce(messageLayer,
        @"\tfunction onMouseLeave()\n"
        "\t{\n"
        "\t\tif(!parent.selProcessLock && onleave !== void) Scripts.eval(onleave);",
        @"\tfunction onMouseLeave()\n"
        "\t{\n"
        "\t\tif(typeof global.__amagamiArmedGuideButton != \"undefined\" &&\n"
        "\t\t\tglobal.__amagamiArmedGuideButton === this)\n"
        "\t\t\tglobal.__amagamiArmedGuideButton = 0;\n"
        "\t\tif(!parent.selProcessLock && onleave !== void) Scripts.eval(onleave);",
        @"messagelayer two-tap disarm");
    if (!messageLayer) { ShellLog(@"two-tap overlay skipped"); goto overlayDone; }
    {
        // Right click (two-finger tap) on the message window itself
        // never reached onPrimaryRightClick: MessageLayer.onMouseDown
        // has no mbRight branch, unlike BaseLayer/CharacterLayer.
        // Tapping the lower half during voice/text therefore did
        // nothing. Route it like the other layers.
        NSString *patched = ReplaceOnce(messageLayer,
            @"\tfunction onMouseDown(x, y, button)\n"
            "\t{\n"
            "\t\tlastMouseDownX = x;\n"
            "\t\tlastMouseDownY = y;\n"
            "\n"
            "\t\tinternalOnMouseDown(x - imageLeft, y - imageTop, button);",
            @"\tfunction onMouseDown(x, y, button)\n"
            "\t{\n"
            "\t\tlastMouseDownX = x;\n"
            "\t\tlastMouseDownY = y;\n"
            "\n"
            "\t\tif(button == mbRight)\n"
            "\t\t{\n"
            "\t\t\twindow.onPrimaryRightClick();\n"
            "\t\t\treturn;\n"
            "\t\t}\n"
            "\t\tinternalOnMouseDown(x - imageLeft, y - imageTop, button);",
            @"messagelayer right click menu");
        if (patched) messageLayer = patched;
        else ShellLog(@"messagelayer right-click overlay skipped");
    }
    if (!WriteScript([projectPath stringByAppendingPathComponent:@"system/MessageLayer.tjs"], messageLayer))
        return NO;

overlayDone:
    ShellLog(@"overlay generated");
    return YES;
}

#pragma mark - Folder selection

static BOOL IsGameFolder(NSURL *url)
{
    NSString *xp3 = [[url path] stringByAppendingPathComponent:@"data.xp3"];
    return [[NSFileManager defaultManager] fileExistsAtPath:xp3];
}

// Launcher screen: background artwork with a yellow button drawn into it.
// Tapping the yellow button opens the folder picker; once a valid game
// folder is chosen its name is shown under the button and the start
// button appears.
@interface AmagamiLauncherViewController : UIViewController <UIDocumentPickerDelegate>
@property (nonatomic, strong) NSURL *folderURL;
@property (nonatomic, assign) BOOL started;
@property (nonatomic, strong) UIButton *pickButton;
@property (nonatomic, strong) UILabel *folderLabel;
@property (nonatomic, strong) UIButton *startButton;
@property (nonatomic, strong) UIImageView *bgView;
@property (nonatomic, strong) UIVisualEffectView *blurView;
@property (nonatomic, assign) BOOL inputReady;
@property (nonatomic, assign) BOOL pendingStart;
@property (nonatomic, assign) BOOL pendingPick;
@property (nonatomic, assign) BOOL transitioning;
@property (nonatomic, assign) BOOL revealed;
@property (nonatomic, assign) BOOL appeared;
@property (nonatomic, assign) BOOL forceReady;
@end

@implementation AmagamiLauncherViewController

- (UIInterfaceOrientationMask)supportedInterfaceOrientations
{
    return UIInterfaceOrientationMaskLandscape;
}

- (UIInterfaceOrientation)preferredInterfaceOrientationForPresentation
{
    return UIInterfaceOrientationLandscapeRight;
}

- (BOOL)shouldAutorotate
{
    return YES;
}

- (void)setInputReady:(BOOL)ready
{
    if (ready && self.inputReady) return;
    // Build #47 log: input was enabled before viewDidAppear, while
    // the launch screen was still rotating/fading, so the first tap
    // on the start button was swallowed. Only enable input once the
    // launcher has actually appeared (failsafe excepted).
    if (ready && !self.appeared && !self.forceReady) return;
    // Must assign the ivar directly: self.inputReady = ready here would
    // re-enter this setter forever (stack overflow in viewDidLoad,
    // which calls setInputReady:NO before finishing).
    _inputReady = ready;
    self.startButton.enabled = ready;
    self.pickButton.enabled = ready;
    if (ready) {
        // The launcher stays hidden behind the black window until
        // rotation has finished, so the user never sees it swing
        // from portrait to landscape and never taps mid-animation.
        if (!self.revealed) {
            self.revealed = YES;
            [UIView animateWithDuration:0.15 animations:^{
                self.view.alpha = 1.0;
            }];
        }
        ShellLog(@"launcher input ready");
        if (self.pendingStart) { self.pendingStart = NO; [self startGame]; }
        else if (self.pendingPick) { self.pendingPick = NO; [self pickFolder]; }
    }
}

- (void)viewWillTransitionToSize:(CGSize)size
       withTransitionCoordinator:(id<UIViewControllerTransitionCoordinator>)coordinator
{
    [super viewWillTransitionToSize:size
          withTransitionCoordinator:coordinator];
    // Bounds already report the landscape size at the START of the
    // rotation animation, so layout alone must not enable input:
    // taps landing mid-animation are swallowed (first tap only
    // flickers). Wait for the transition to actually finish.
    self.transitioning = YES;
    [self setInputReady:NO];
    [coordinator animateAlongsideTransition:nil
                                 completion:^(id<UIViewControllerTransitionCoordinatorContext> ctx) {
        self.transitioning = NO;
        CGSize now = self.view.bounds.size;
        ShellLog([NSString stringWithFormat:
            @"launcher transition done %.0fx%.0f", now.width, now.height]);
        if (now.width > now.height)
            [self setInputReady:YES];
    }];
}

- (void)viewDidAppear:(BOOL)animated
{
    [super viewDidAppear:animated];
    CGSize now = self.view.bounds.size;
    ShellLog([NSString stringWithFormat:
        @"launcher appeared %.0fx%.0f", now.width, now.height]);
    self.appeared = YES;
    if (now.width > now.height) {
        // Let the launch-screen fade/rotation settle before
        // revealing and enabling input, so the first tap lands.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW,
                                     (int64_t)(0.3 * NSEC_PER_SEC)),
                       dispatch_get_main_queue(), ^{
            if (!self.transitioning &&
                self.view.bounds.size.width >
                    self.view.bounds.size.height)
                [self setInputReady:YES];
        });
        return;
    }
    // Still portrait: ask the scene to rotate to landscape now,
    // while the launcher is still hidden behind black.
    [self setNeedsUpdateOfSupportedInterfaceOrientations];
    UIWindowScene *scene = self.view.window.windowScene;
    if (@available(iOS 16.0, *)) {
        if (scene) {
            UIWindowSceneGeometryPreferencesIOS *prefs =
                [[UIWindowSceneGeometryPreferencesIOS alloc]
                    initWithInterfaceOrientations:
                        UIInterfaceOrientationMaskLandscape];
            [scene requestGeometryUpdateWithPreferences:prefs
                                           errorHandler:^(NSError *error) {
                ShellLog([NSString stringWithFormat:
                    @"geometry update failed: %@", error]);
            }];
        }
    }
}

- (void)viewDidLoad
{
    [super viewDidLoad];
    ShellLog(@"launcher viewDidLoad start");
    self.view.backgroundColor = UIColor.blackColor;
    // Hidden until landscape + input ready (see setInputReady:);
    // the shell window behind is black, matching the launch screen.
    self.view.alpha = 0.0;
    UIImage *art = [UIImage imageNamed:@"LauncherBackground"];
    UIImageView *bgFill = [[UIImageView alloc] initWithImage:art];
    bgFill.contentMode = UIViewContentModeScaleAspectFill;
    bgFill.clipsToBounds = YES;
    bgFill.frame = self.view.bounds;
    bgFill.autoresizingMask = UIViewAutoresizingFlexibleWidth |
                              UIViewAutoresizingFlexibleHeight;
    [self.view addSubview:bgFill];
    UIVisualEffectView *blur = [[UIVisualEffectView alloc]
        initWithEffect:[UIBlurEffect effectWithStyle:UIBlurEffectStyleDark]];
    blur.frame = self.view.bounds;
    blur.autoresizingMask = UIViewAutoresizingFlexibleWidth |
                            UIViewAutoresizingFlexibleHeight;
    [self.view addSubview:blur];
    self.blurView = blur;
    UIImageView *bg = [[UIImageView alloc] initWithImage:art];
    bg.contentMode = UIViewContentModeScaleAspectFit;
    bg.frame = self.view.bounds;
    // Frame is set explicitly in viewDidLayoutSubviews.
    bg.autoresizingMask = UIViewAutoresizingNone;
    [self.view addSubview:bg];
    self.bgView = bg;
    // Window-size/fill option removed: always aspect-fit artwork
    // over the blurred fill, and drop any saved fill setting.
    [[NSUserDefaults standardUserDefaults]
        removeObjectForKey:@"AmagamiLauncherFillMode"];
    self.blurView.hidden = NO;
    ShellLog(@"launcher viewDidLoad bg done");

    self.pickButton = [UIButton buttonWithType:UIButtonTypeCustom];
    [self.pickButton setTitle:@"게임 폴더 선택" forState:UIControlStateNormal];
    [self.pickButton setTitleColor:UIColor.blackColor
                          forState:UIControlStateNormal];
    [self.pickButton setTitleColor:UIColor.blackColor forState:UIControlStateDisabled];
    self.pickButton.titleLabel.font =
        [UIFont boldSystemFontOfSize:22];
    [self.pickButton addTarget:self action:@selector(pickFolder)
              forControlEvents:UIControlEventTouchDown |
                               UIControlEventTouchUpInside];
    [self.view addSubview:self.pickButton];

    self.folderLabel = [[UILabel alloc] init];
    self.folderLabel.textAlignment = NSTextAlignmentCenter;
    self.folderLabel.textColor = UIColor.whiteColor;
    self.folderLabel.font = [UIFont systemFontOfSize:16];
    self.folderLabel.numberOfLines = 1;
    self.folderLabel.lineBreakMode = NSLineBreakByTruncatingTail;
    self.folderLabel.backgroundColor =
        [UIColor.blackColor colorWithAlphaComponent:0.55];
    self.folderLabel.layer.cornerRadius = 8;
    self.folderLabel.layer.masksToBounds = YES;
    [self.view addSubview:self.folderLabel];

    self.startButton = [UIButton buttonWithType:UIButtonTypeCustom];
    [self.startButton setTitle:@"게임 시작 ▶" forState:UIControlStateNormal];
    [self.startButton setTitleColor:UIColor.whiteColor
                           forState:UIControlStateNormal];
    [self.startButton setTitleColor:UIColor.whiteColor forState:UIControlStateDisabled];
    self.startButton.titleLabel.font =
        [UIFont boldSystemFontOfSize:21];
    self.startButton.backgroundColor =
        [UIColor.blackColor colorWithAlphaComponent:0.6];
    self.startButton.layer.cornerRadius = 10;
    [self.startButton addTarget:self action:@selector(startGame)
               forControlEvents:UIControlEventTouchDown |
                                UIControlEventTouchUpInside];
    [self.view addSubview:self.startButton];


    ShellLog(@"launcher viewDidLoad buttons done");
    [self refreshFolderUI];
    // The app may launch portrait and rotate to landscape; taps during
    // that animation are swallowed by the transition (first tap only
    // flickers). Keep buttons disabled until the view is landscape,
    // with a timer fallback so input can never stay locked.
    [self setInputReady:NO];
    // Normal path: landscape layout (no transition) or transition
    // completion enables input and reveals the launcher. This timer
    // only covers a launch that is already landscape but somehow
    // missed the layout hook; it must not fire mid-rotation.
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,
                                 (int64_t)(1.2 * NSEC_PER_SEC)),
                   dispatch_get_main_queue(), ^{
        CGSize now = self.view.bounds.size;
        if (self.appeared && !self.transitioning &&
            now.width > now.height)
            [self setInputReady:YES];
    });
    // Failsafe: never leave a black, input-locked launcher.
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,
                                 (int64_t)(2.5 * NSEC_PER_SEC)),
                   dispatch_get_main_queue(), ^{
        if (!self.inputReady) {
            ShellLog(@"launcher input ready (failsafe)");
            self.transitioning = NO;
            self.forceReady = YES;
            [self setInputReady:YES];
        }
    });
    ShellLog(@"launcher viewDidLoad done");
}

- (void)refreshFolderUI
{
    if (self.folderURL) {
        self.folderLabel.text =
            [NSString stringWithFormat:@"폴더: %@",
                self.folderURL.lastPathComponent];
    } else {
        self.folderLabel.text = @"게임 폴더가 선택되지 않았어요 (data.xp3가 있는 폴더)";
    }
    [self.view setNeedsLayout];
}

// The yellow button is part of the artwork: 800x450 (16:9) on iPhone,
// 800x600 (4:3) on iPad. Place the touch target and labels relative to
// the displayed artwork rect for the current idiom. The artwork is
// always aspect-fit over the blurred fill (no fill/stretch mode).
- (void)viewDidLayoutSubviews
{
    [super viewDidLayoutSubviews];
    // Layout can run before viewDidLoad finishes creating subviews;
    // measuring the folder label then would put a nil font into the
    // attributes dictionary and crash.
    if (!self.pickButton || !self.folderLabel || !self.startButton ||
        !self.bgView)
        return;
    BOOL phone = UIDevice.currentDevice.userInterfaceIdiom ==
                 UIUserInterfaceIdiomPhone;
    CGFloat artW = 800.0;
    CGFloat artH = phone ? 450.0 : 600.0;
    CGSize bounds = self.view.bounds.size;
    CGFloat fitScale = MIN(bounds.width / artW, bounds.height / artH);
    CGSize img = CGSizeMake(artW * fitScale, artH * fitScale);
    CGPoint origin = CGPointMake((bounds.width - img.width) / 2.0,
                                 (bounds.height - img.height) / 2.0);
    self.bgView.frame = CGRectMake(origin.x, origin.y,
                                   img.width, img.height);
    self.bgView.contentMode = UIViewContentModeScaleAspectFit;
    CGRect yellow = phone
        ? CGRectMake(origin.x + img.width * 0.356,
                     origin.y + img.height * 0.851,
                     img.width * 0.288,
                     img.height * 0.102)
        : CGRectMake(origin.x + img.width * 0.356,
                     origin.y + img.height * 0.763,
                     img.width * 0.287,
                     img.height * 0.077);
    // Keep the yellow button on screen.
    CGFloat margin = 8.0;
    if (CGRectGetMaxY(yellow) > bounds.height - margin)
        yellow.origin.y = bounds.height - margin - yellow.size.height;
    if (yellow.origin.y < margin) yellow.origin.y = margin;
    if (CGRectGetMaxX(yellow) > bounds.width - margin)
        yellow.origin.x = bounds.width - margin - yellow.size.width;
    if (yellow.origin.x < margin) yellow.origin.x = margin;
    self.pickButton.frame = yellow;
    self.startButton.frame = CGRectMake(
        CGRectGetMidX(yellow) - 72.0,
        CGRectGetMinY(yellow) - 52.0, 144.0, 40.0);
    // Folder label hugs its text; long names truncate with an ellipsis.
    UIFont *labelFont = self.folderLabel.font
        ?: [UIFont systemFontOfSize:16];
    CGFloat textW = [self.folderLabel.text ?: @""
        sizeWithAttributes:@{NSFontAttributeName: labelFont}].width;
    CGFloat labelW = MAX(0.0, MIN(textW + 24.0, MIN(bounds.width - 32.0, 420.0)));
    CGFloat labelY = phone
        ? CGRectGetMinY(self.startButton.frame) - 36.0
        : CGRectGetMaxY(yellow) + 10.0;
    if (labelY + 26.0 > bounds.height - margin)
        labelY = bounds.height - margin - 26.0;
    CGFloat labelX = CGRectGetMidX(yellow) - labelW / 2.0;
    labelX = MAX(margin, MIN(labelX, bounds.width - margin - labelW));
    self.folderLabel.frame = CGRectMake(labelX, labelY, labelW, 26.0);
    if (bounds.width > bounds.height && !self.inputReady &&
        !self.transitioning) {
        // Enable on the next runloop tick, after this layout pass
        // has settled. During a rotation animation bounds are
        // already landscape, but transitioning blocks this path;
        // the transition completion enables input instead.
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.appeared && !self.transitioning &&
                self.view.bounds.size.width >
                    self.view.bounds.size.height)
                [self setInputReady:YES];
        });
    }
}

- (void)pickFolder
{
    if (!self.inputReady) { self.pendingPick = YES; return; }
    if (self.presentedViewController) return;
    UIDocumentPickerViewController *picker =
        [[UIDocumentPickerViewController alloc]
            initForOpeningContentTypes:@[UTTypeFolder] asCopy:NO];
    picker.delegate = self;
    picker.allowsMultipleSelection = NO;
    ShellLog(@"presenting folder picker");
    [self presentViewController:picker animated:YES completion:nil];
}

- (void)documentPicker:(UIDocumentPickerViewController *)controller
    didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls
{
    NSURL *url = urls.firstObject;
    if (!url) return;
    BOOL scoped = [url startAccessingSecurityScopedResource];
    if (!IsGameFolder(url)) {
        if (scoped) [url stopAccessingSecurityScopedResource];
        self.folderLabel.text = @"data.xp3가 있는 폴더를 골라줘";
        [self.view setNeedsLayout];
        ShellLog(@"picked folder has no data.xp3");
        return;
    }
    NSError *error = nil;
    NSData *bookmark = [url bookmarkDataWithOptions:0
                     includingResourceValuesForKeys:nil
                                      relativeToURL:nil error:&error];
    if (bookmark) {
        [[NSUserDefaults standardUserDefaults] setObject:bookmark
                                                  forKey:@"AmagamiGameFolderBookmark"];
    } else {
        ShellLog([NSString stringWithFormat:@"bookmark save failed: %@", error]);
    }
    self.folderURL = url;
    [self refreshFolderUI];
    ShellLog([NSString stringWithFormat:@"game folder picked: %@", url.path]);
}

- (void)startGame
{
    if (!self.inputReady) { self.pendingStart = YES; return; }
    if (self.folderURL) {
        self.started = YES;
    } else {
        self.folderLabel.text = @"먼저 게임 폴더를 선택해 주세요";
        [self.view setNeedsLayout];
    }
}

@end

static UIWindow *gShellWindow = nil;

static NSURL *ResolveGameFolder(void)
{
    NSURL *initial = nil;
    NSData *bookmark = [[NSUserDefaults standardUserDefaults]
        dataForKey:@"AmagamiGameFolderBookmark"];
    if (bookmark) {
        BOOL stale = NO;
        NSError *error = nil;
        NSURL *url = [NSURL URLByResolvingBookmarkData:bookmark
                                               options:0
                                         relativeToURL:nil
                                   bookmarkDataIsStale:&stale
                                                 error:&error];
        if (url && [url startAccessingSecurityScopedResource] &&
            IsGameFolder(url)) {
            ShellLog([NSString stringWithFormat:@"bookmark restored: %@",
                                                 url.path]);
            initial = url;
        } else {
            ShellLog([NSString stringWithFormat:@"bookmark unusable: %@",
                                                 error]);
        }
    }

    // SDL's launch window may have no root view controller yet, so the
    // launcher lives in the shell's own window.
    UIWindowScene *scene = nil;
    for (UIScene *s in UIApplication.sharedApplication.connectedScenes) {
        if ([s isKindOfClass:[UIWindowScene class]]) {
            scene = (UIWindowScene *)s;
            break;
        }
    }
    gShellWindow = scene ? [[UIWindow alloc] initWithWindowScene:scene]
                         : [[UIWindow alloc]
                               initWithFrame:UIScreen.mainScreen.bounds];
    AmagamiLauncherViewController *launcher =
        [[AmagamiLauncherViewController alloc] init];
    launcher.folderURL = initial;
    ShellLog(@"launcher created");
    gShellWindow.rootViewController = launcher;
    gShellWindow.windowLevel = UIWindowLevelAlert - 1;
    gShellWindow.backgroundColor = UIColor.blackColor;
    [gShellWindow makeKeyAndVisible];
    [launcher.view setNeedsLayout];
    [launcher.view layoutIfNeeded];
    ShellLog(@"launcher shown");
    while (!launcher.started) {
        [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode
                                 beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
    }
    NSURL *url = launcher.folderURL;
    gShellWindow.hidden = YES;
    gShellWindow = nil;
    return url;
}

#pragma mark - Project folder

static BOOL PrepareProjectFolder(NSString *gameFolder, NSString *projectPath)
{
    NSFileManager *fm = [NSFileManager defaultManager];
    [fm removeItemAtPath:projectPath error:nil];
    if (![fm createDirectoryAtPath:projectPath withIntermediateDirectories:YES
                        attributes:nil error:nil]) {
        ShellLog(@"project folder create failed");
        return NO;
    }
    NSArray<NSString *> *items = [fm contentsOfDirectoryAtPath:gameFolder error:nil];
    for (NSString *item in items) {
        NSString *src = [gameFolder stringByAppendingPathComponent:item];
        NSString *dst = [projectPath stringByAppendingPathComponent:item];
        NSError *error = nil;
        if (![fm createSymbolicLinkAtPath:dst withDestinationPath:src error:&error]) {
            ShellLog([NSString stringWithFormat:@"symlink failed %@: %@", item, error]);
        }
    }
    return GenerateOverlay(gameFolder, projectPath);
}

#pragma mark - Entry

extern "C" int AmagamiShellPrepare(int *argc, char ***argv)
{
    [[AVAudioSession sharedInstance] setCategory:AVAudioSessionCategoryPlayback error:nil];
    [[AVAudioSession sharedInstance] setActive:YES error:nil];
    @autoreleasepool {
        NSArray<NSString *> *support = NSSearchPathForDirectoriesInDomains(
            NSApplicationSupportDirectory, NSUserDomainMask, YES);
        gDataPath = [support.firstObject stringByAppendingPathComponent:@"Amagami0make"];
        [[NSFileManager defaultManager] createDirectoryAtPath:gDataPath
                                  withIntermediateDirectories:YES attributes:nil error:nil];
        // Bookmark save folder (Config.tjs saveDataLocation points
        // here); KAG does not create it before writing.
        [[NSFileManager defaultManager]
            createDirectoryAtPath:[gDataPath stringByAppendingPathComponent:@"amgm_TG_save"]
            withIntermediateDirectories:YES attributes:nil error:nil];
        gProjectPath = [gDataPath stringByAppendingPathComponent:@"project"];
        InstallCrashHandler();
        {
            NSString *docs = NSSearchPathForDirectoriesInDomains(
                NSDocumentDirectory, NSUserDomainMask, YES).firstObject;
            NSString *elog = [docs stringByAppendingPathComponent:@"engine.log"];
            freopen(elog.UTF8String, "w", stdout);
            freopen(elog.UTF8String, "a", stderr);
            setvbuf(stdout, NULL, _IONBF, 0);
            setvbuf(stderr, NULL, _IONBF, 0);
        }
        ShellLog(@"shell prepare start");

        gGameFolder = ResolveGameFolder();
        if (!gGameFolder) { ShellLog(@"no game folder"); return 1; }
        ShellLog([NSString stringWithFormat:@"game folder: %@", gGameFolder.path]);

        if (!PrepareProjectFolder(gGameFolder.path, gProjectPath)) {
            ShellLog(@"project prepare failed");
            return 1;
        }
        setenv("AMAGAMI_PROJECT_PATH", gProjectPath.UTF8String, 1);
        // Game screen is fixed at the original 4:3 letterbox; make
        // sure no stale fill flag reaches the engine.
        unsetenv("AMAGAMI_FILL_MODE");

        // argv: [0]=exe, project folder, -datapath=<sandbox>, -debugwin=no
        static std::vector<std::string> storage;
        static std::vector<char *> newArgv;
        storage.clear();
        newArgv.clear();
        storage.push_back((*argv)[0]);
        storage.push_back(std::string(gProjectPath.UTF8String) + "/");
        storage.push_back(std::string("-datapath=") + gDataPath.UTF8String);
        storage.push_back("-debugwin=no");
        storage.push_back("-deffont=Pyeojin Gothic");
        for (auto &s : storage) newArgv.push_back(const_cast<char *>(s.c_str()));
        newArgv.push_back(nullptr);
        *argc = (int)storage.size();
        *argv = newArgv.data();
        ShellLog(@"shell ready");
        return 0;
    }
}
