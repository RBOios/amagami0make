// AmagamiShell.mm - iOS shell for the Amagami Kirikiri port.
// Folder picker + security-scoped bookmark, sandbox project folder with
// symlinks into the game folder, and runtime script overlay generation
// from the user's own data.xp3. No game data is bundled.
#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#include <zlib.h>
#include <cstring>
#include <string>
#include <vector>
#import "AmagamiShell.h"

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
    "\tvar checked = false;\n"
    "\tvar group = 0;\n"
    "\tvar radio = false;\n"
    "\tfunction MenuItem(window, caption)\n"
    "\t{\n"
    "\t\tthis.window = window;\n"
    "\t\tthis.caption = caption;\n"
    "\t}\n"
    "\tfunction finalize() { children = []; }\n"
    "\tfunction add(child) { children.add(child); return child; }\n"
    "\tfunction onClick() {}\n"
    "}\n\n";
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
                          @"Font.addFont(System.exePath + \"font.ttf\");\n"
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
                         @";saveDataLocation = System.dataPath + \"amgm_TG_save\";",
                         @"config saveDataLocation");
    if (!config) return NO;
    if (!WriteScript([projectPath stringByAppendingPathComponent:@"system/Config.tjs"], config))
        return NO;

    NSString *menus = ExtractXP3Script(xp3, @"system/Menus.tjs");
    if (!menus) { ShellLog(@"Menus.tjs extract failed"); return NO; }
    menus = ReplaceOnce(menus, @"menu.add(this.systemMenu",
                        @"this.menu = new MenuItem(this, \"\");\n\tmenu.add(this.systemMenu",
                        @"menus root");
    if (!menus) return NO;
    menus = [MenuItemStubPrefix() stringByAppendingString:menus];
    if (!WriteScript([projectPath stringByAppendingPathComponent:@"system/Menus.tjs"], menus))
        return NO;

    ShellLog(@"overlay generated");
    return YES;
}

#pragma mark - Folder selection

@interface AmagamiPickerDelegate : NSObject <UIDocumentPickerDelegate>
@property (nonatomic, strong) NSURL *picked;
@property (nonatomic, assign) BOOL done;
@end
@implementation AmagamiPickerDelegate
- (void)documentPicker:(UIDocumentPickerViewController *)controller
    didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls
{
    self.picked = urls.firstObject;
    self.done = YES;
}
- (void)documentPickerWasCancelled:(UIDocumentPickerViewController *)controller
{
    self.done = YES;
}
@end

static UIWindow *gShellWindow = nil;

// SDL's launch window may have no root view controller yet, so the shell
// presents the picker from its own window.
static UIViewController *ShellRootViewController(void)
{
    if (!gShellWindow) {
        UIWindowScene *scene = nil;
        for (UIScene *s in UIApplication.sharedApplication.connectedScenes) {
            if ([s isKindOfClass:[UIWindowScene class]]) {
                scene = (UIWindowScene *)s;
                break;
            }
        }
        gShellWindow = scene ? [[UIWindow alloc] initWithWindowScene:scene]
                             : [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
        UIViewController *root = [[UIViewController alloc] init];
        root.view.backgroundColor = UIColor.blackColor;
        UILabel *label = [[UILabel alloc] initWithFrame:root.view.bounds];
        label.autoresizingMask = UIViewAutoresizingFlexibleWidth | UIViewAutoresizingFlexibleHeight;
        label.textAlignment = NSTextAlignmentCenter;
        label.textColor = UIColor.whiteColor;
        label.numberOfLines = 0;
        label.text = @"게임 폴더를 선택해줘\n(data.xp3가 있는 폴더)";
        [root.view addSubview:label];
        gShellWindow.rootViewController = root;
        gShellWindow.windowLevel = UIWindowLevelAlert - 1;
    }
    [gShellWindow makeKeyAndVisible];
    return gShellWindow.rootViewController;
}

static void HideShellWindow(void)
{
    gShellWindow.hidden = YES;
    gShellWindow = nil;
}

static BOOL IsGameFolder(NSURL *url)
{
    NSString *xp3 = [[url path] stringByAppendingPathComponent:@"data.xp3"];
    return [[NSFileManager defaultManager] fileExistsAtPath:xp3];
}

static NSURL *PickGameFolder(void)
{
    while (YES) {
        AmagamiPickerDelegate *delegate = [[AmagamiPickerDelegate alloc] init];
        UIDocumentPickerViewController *picker =
            [[UIDocumentPickerViewController alloc]
                initForOpeningContentTypes:@[UTTypeFolder] asCopy:NO];
        picker.delegate = delegate;
        picker.allowsMultipleSelection = NO;
        UIViewController *root = ShellRootViewController();
        ShellLog(@"presenting folder picker");
        [root presentViewController:picker animated:YES completion:nil];
        while (!delegate.done) {
            [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode
                                     beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
        }
        if (!delegate.picked) continue; // cancelled: ask again
        NSURL *url = delegate.picked;
        BOOL scoped = [url startAccessingSecurityScopedResource];
        if (IsGameFolder(url)) {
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
            (void)scoped;
            HideShellWindow();
            return url;
        }
        if (scoped) [url stopAccessingSecurityScopedResource];
        ShellLog(@"picked folder has no data.xp3, asking again");
    }
}

static NSURL *ResolveGameFolder(void)
{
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
        if (url && [url startAccessingSecurityScopedResource] && IsGameFolder(url)) {
            ShellLog([NSString stringWithFormat:@"bookmark restored: %@", url.path]);
            return url;
        }
        ShellLog([NSString stringWithFormat:@"bookmark unusable: %@", error]);
    }
    return PickGameFolder();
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
    @autoreleasepool {
        NSArray<NSString *> *support = NSSearchPathForDirectoriesInDomains(
            NSApplicationSupportDirectory, NSUserDomainMask, YES);
        gDataPath = [support.firstObject stringByAppendingPathComponent:@"Amagami0make"];
        [[NSFileManager defaultManager] createDirectoryAtPath:gDataPath
                                  withIntermediateDirectories:YES attributes:nil error:nil];
        gProjectPath = [gDataPath stringByAppendingPathComponent:@"project"];
        ShellLog(@"shell prepare start");

        gGameFolder = ResolveGameFolder();
        if (!gGameFolder) { ShellLog(@"no game folder"); return 1; }
        ShellLog([NSString stringWithFormat:@"game folder: %@", gGameFolder.path]);

        if (!PrepareProjectFolder(gGameFolder.path, gProjectPath)) {
            ShellLog(@"project prepare failed");
            return 1;
        }
        setenv("AMAGAMI_PROJECT_PATH", gProjectPath.UTF8String, 1);

        // argv: [0]=exe, project folder, -datapath=<sandbox>, -debugwin=no
        static std::vector<std::string> storage;
        static std::vector<char *> newArgv;
        storage.clear();
        newArgv.clear();
        storage.push_back((*argv)[0]);
        storage.push_back(std::string(gProjectPath.UTF8String) + "/");
        storage.push_back(std::string("-datapath=") + gDataPath.UTF8String);
        storage.push_back("-debugwin=no");
        for (auto &s : storage) newArgv.push_back(const_cast<char *>(s.c_str()));
        newArgv.push_back(nullptr);
        *argc = (int)storage.size();
        *argv = newArgv.data();
        ShellLog(@"shell ready");
        return 0;
    }
}
