"""Attach the app bundle's microphone permission handler to the WebKit view."""

import ctypes


def configure_microphone(port):
    import AppKit
    from webview.platforms.cocoa import BrowserView

    configure = ctypes.CDLL(None).NeveConfigureMicrophone
    configure.argtypes = [ctypes.c_char_p, ctypes.c_int]
    configure.restype = ctypes.c_int
    if not configure(BrowserView.BrowserDelegate.__name__.encode("ascii"), port):
        raise RuntimeError("Falha ao configurar a permissao de microfone da janela Neve.")

    class NeveAppDelegate(BrowserView.AppDelegate):
        def applicationShouldTerminate_(self, app):
            # Route Quit through windowWillClose so the launcher can stop its backend.
            for instance in list(BrowserView.instances.values()):
                if BrowserView.should_close(instance.pywebview_window):
                    instance.destroy()
            return AppKit.NSTerminateCancel

    BrowserView.AppDelegate = NeveAppDelegate
