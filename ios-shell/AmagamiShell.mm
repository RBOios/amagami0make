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
@property (nonatomic, strong) UIButton *sizeButton;
@property (nonatomic, strong) UIImageView *bgView;
@property (nonatomic, strong) UIVisualEffectView *blurView;
@property (nonatomic, assign) BOOL fillMode;
@property (nonatomic, assign) BOOL inputReady;
@property (nonatomic, assign) BOOL pendingStart;
@property (nonatomic, assign) BOOL pendingPick;
@end

@implementation AmagamiLauncherViewController

- (UIInterfaceOrientationMask)supportedInterfaceOrientations
{
    return UIInterfaceOrientationMaskLandscape;
}

- (void)setInputReady:(BOOL)ready
{
    if (ready && self.inputReady) return;
    // Must assign the ivar directly: self.inputReady = ready here would
    // re-enter this setter forever (stack overflow in viewDidLoad,
    // which calls setInputReady:NO before finishing).
    _inputReady = ready;
    self.startButton.enabled = ready;
    self.pickButton.enabled = ready;
    self.sizeButton.enabled = ready;
    if (ready) {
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
    [self setInputReady:NO];
    [coordinator animateAlongsideTransition:nil
                                 completion:^(id<UIViewControllerTransitionCoordinatorContext> ctx) {
        [self setInputReady:YES];
    }];
}

- (void)viewDidLoad
{
    [super viewDidLoad];
    ShellLog(@"launcher viewDidLoad start");
    self.view.backgroundColor = UIColor.blackColor;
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
    // Frame is set explicitly in viewDidLayoutSubviews (fill mode on
    // iPhone stretches the artwork horizontally only).
    bg.autoresizingMask = UIViewAutoresizingNone;
    [self.view addSubview:bg];
    self.bgView = bg;
    self.fillMode = [[NSUserDefaults standardUserDefaults]
        boolForKey:@"AmagamiLauncherFillMode"];
    [self applyFillMode];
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

    self.sizeButton = [UIButton buttonWithType:UIButtonTypeCustom];
    [self.sizeButton setTitle:@"창 크기" forState:UIControlStateNormal];
    [self.sizeButton setTitleColor:UIColor.whiteColor
                          forState:UIControlStateNormal];
    [self.sizeButton setTitleColor:UIColor.whiteColor forState:UIControlStateDisabled];
    self.sizeButton.titleLabel.font = [UIFont boldSystemFontOfSize:15];
    self.sizeButton.backgroundColor =
        [UIColor.blackColor colorWithAlphaComponent:0.6];
    self.sizeButton.layer.cornerRadius = 10;
    [self.sizeButton addTarget:self action:@selector(showSizeOptions)
              forControlEvents:UIControlEventTouchUpInside];
    [self.view addSubview:self.sizeButton];

    ShellLog(@"launcher viewDidLoad buttons done");
    [self refreshFolderUI];
    // The app may launch portrait and rotate to landscape; taps during
    // that animation are swallowed by the transition (first tap only
    // flickers). Keep buttons disabled until the view is landscape,
    // with a timer fallback so input can never stay locked.
    [self setInputReady:NO];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,
                                 (int64_t)(1.2 * NSEC_PER_SEC)),
                   dispatch_get_main_queue(), ^{
        [self setInputReady:YES];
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
// the displayed artwork rect for the current idiom. In fill mode on
// iPhone the artwork keeps its aspect-fit height and stretches
// horizontally only (non-uniform scale, no cropping); on iPad fill
// mode keeps the aspect-fill crop.
- (void)viewDidLayoutSubviews
{
    [super viewDidLayoutSubviews];
    // Layout can run before viewDidLoad finishes creating subviews;
    // measuring the folder label then would put a nil font into the
    // attributes dictionary and crash.
    if (!self.pickButton || !self.folderLabel || !self.startButton ||
        !self.sizeButton || !self.bgView)
        return;
    BOOL phone = UIDevice.currentDevice.userInterfaceIdiom ==
                 UIUserInterfaceIdiomPhone;
    CGFloat artW = 800.0;
    CGFloat artH = phone ? 450.0 : 600.0;
    CGSize bounds = self.view.bounds.size;
    CGFloat fitScale = MIN(bounds.width / artW, bounds.height / artH);
    CGSize img;
    if (self.fillMode && phone) {
        img = CGSizeMake(bounds.width, artH * fitScale);
    } else if (self.fillMode) {
        CGFloat scale = MAX(bounds.width / artW, bounds.height / artH);
        img = CGSizeMake(artW * scale, artH * scale);
    } else {
        img = CGSizeMake(artW * fitScale, artH * fitScale);
    }
    CGPoint origin = CGPointMake((bounds.width - img.width) / 2.0,
                                 (bounds.height - img.height) / 2.0);
    self.bgView.frame = CGRectMake(origin.x, origin.y,
                                   img.width, img.height);
    self.bgView.contentMode = (self.fillMode && phone)
        ? UIViewContentModeScaleToFill
        : UIViewContentModeScaleAspectFit;
    CGRect yellow = phone
        ? CGRectMake(origin.x + img.width * 0.356,
                     origin.y + img.height * 0.851,
                     img.width * 0.288,
                     img.height * 0.102)
        : CGRectMake(origin.x + img.width * 0.356,
                     origin.y + img.height * 0.763,
                     img.width * 0.287,
                     img.height * 0.077);
    // Keep the yellow button on screen in fill mode, where the artwork
    // rect extends past the bounds and would crop it.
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
    self.sizeButton.frame = CGRectMake(
        CGRectGetMaxX(self.startButton.frame) + 8.0,
        CGRectGetMinY(self.startButton.frame), 76.0, 40.0);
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
    if (bounds.width > bounds.height && !self.inputReady) {
        // Enable on the next runloop tick, after this layout pass and
        // any rotation animation frame have settled.
            dispatch_async(dispatch_get_main_queue(), ^{
            if (self.view.bounds.size.width >
                self.view.bounds.size.height)
                [self setInputReady:YES];
        });
    }
}

- (void)applyFillMode
{
    // Artwork frame/contentMode are resolved in viewDidLayoutSubviews.
    self.blurView.hidden = self.fillMode;
    [self.view setNeedsLayout];
}

- (void)setFillMode:(BOOL)fill
{
    // Must assign the ivar directly: self.fillMode = fill here would
    // re-enter this setter forever (stack overflow at launch, since
    // viewDidLoad assigns fillMode from NSUserDefaults).
    _fillMode = fill;
    [[NSUserDefaults standardUserDefaults] setBool:self.fillMode
                                            forKey:@"AmagamiLauncherFillMode"];
    [self applyFillMode];
    [self.view setNeedsLayout];
    [self.view layoutIfNeeded];
}

- (void)showSizeOptions
{
    UIAlertController *sheet = [UIAlertController
        alertControllerWithTitle:@"창 크기"
                         message:nil
                  preferredStyle:UIAlertControllerStyleActionSheet];
    [sheet addAction:[UIAlertAction
        actionWithTitle:self.fillMode ? @"✓ 화면 비율에 맞게 꽉 채우기"
                                      : @"화면 비율에 맞게 꽉 채우기"
                  style:UIAlertActionStyleDefault
                handler:^(UIAlertAction *action) {
                    [self setFillMode:YES];
                }]];
    [sheet addAction:[UIAlertAction
        actionWithTitle:self.fillMode ? @"기본 비율" : @"✓ 기본 비율"
                  style:UIAlertActionStyleDefault
                handler:^(UIAlertAction *action) {
                    [self setFillMode:NO];
                }]];
    [sheet addAction:[UIAlertAction actionWithTitle:@"취소"
                                              style:UIAlertActionStyleCancel
                                            handler:nil]];
    sheet.popoverPresentationController.sourceView = self.sizeButton;
    sheet.popoverPresentationController.sourceRect = self.sizeButton.bounds;
    [self presentViewController:sheet animated:YES completion:nil];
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
        BOOL fill = [[NSUserDefaults standardUserDefaults]
            boolForKey:@"AmagamiLauncherFillMode"];
        setenv("AMAGAMI_FILL_MODE", fill ? "1" : "0", 1);
        ShellLog(fill ? @"fill mode on" : @"fill mode off");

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
