/* Run the managed Python in the app bundle's process for macOS privacy services. */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#import <AVFoundation/AVFoundation.h>
#import <WebKit/WebKit.h>
#import <objc/runtime.h>

static NSInteger nevePort;

@interface NeveCapturePermission : NSObject <WKUIDelegate>
@end

@implementation NeveCapturePermission
- (void)webView:(WKWebView *)webView
    requestMediaCapturePermissionForOrigin:(WKSecurityOrigin *)origin
    initiatedByFrame:(WKFrameInfo *)frame
    type:(WKMediaCaptureType)type
    decisionHandler:(void (^)(WKPermissionDecision))decision
{
    (void)webView;
    if (type != WKMediaCaptureTypeMicrophone || !frame.isMainFrame ||
        ![origin.protocol isEqualToString:@"http"] ||
        ![origin.host isEqualToString:@"127.0.0.1"] || origin.port != nevePort) {
        decision(WKPermissionDecisionDeny);
        return;
    }

    AVAuthorizationStatus status = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio];
    if (status == AVAuthorizationStatusNotDetermined) {
        [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL granted) {
            dispatch_async(dispatch_get_main_queue(), ^{
                decision(granted ? WKPermissionDecisionGrant : WKPermissionDecisionDeny);
            });
        }];
    } else {
        decision(status == AVAuthorizationStatusAuthorized ? WKPermissionDecisionGrant : WKPermissionDecisionDeny);
    }
}
@end

// Extend the desktop view's delegate while retaining its navigation and downloads.
int NeveConfigureMicrophone(const char *delegateName, int port)
{
    Class delegate = objc_lookUpClass(delegateName);
    SEL selector = @selector(webView:requestMediaCapturePermissionForOrigin:initiatedByFrame:type:decisionHandler:);
    Method method = class_getInstanceMethod(NeveCapturePermission.class, selector);
    if (!delegate || !method) {
        return 0;
    }
    nevePort = port;
    return class_addMethod(delegate, selector, method_getImplementation(method), method_getTypeEncoding(method));
}


int main(int argc, char **argv)
{
    if (argc < 4) {
        fputs("Abra a Neve com Iniciar Neve.app ou iniciar.command.\n", stderr);
        return 2;
    }
    void *library = dlopen(argv[2], RTLD_NOW | RTLD_GLOBAL);
    if (!library) {
        fprintf(stderr, "Não foi possível carregar o Python da Neve: %s\n", dlerror());
        return 1;
    }
    int (*python_main)(int, char **) = dlsym(library, "Py_BytesMain");
    if (!python_main) {
        fputs("O Python da Neve está incompleto. Execute o instalador.\n", stderr);
        return 1;
    }
    if (setenv("PYTHONEXECUTABLE", argv[1], 1) ||
        setenv("NEVE_MACOS_COCOA_HOST", argv[0], 1)) {
        perror("Neve");
        return 1;
    }
    argv[2] = argv[1];
    return python_main(argc - 2, argv + 2);
}
