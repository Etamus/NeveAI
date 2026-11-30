"""Private PyUNO subprocess. Run with the project-local LibreOffice Python only."""

import sys
import time
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import uno
import unohelper
from com.sun.star.beans import PropertyValue
from com.sun.star.connection import NoConnectException
from com.sun.star.document.MacroExecMode import NEVER_EXECUTE
from com.sun.star.document.UpdateDocMode import NO_UPDATE
from com.sun.star.task import XInteractionAbort, XInteractionHandler


class AbortInteractions(unohelper.Base, XInteractionHandler):
    def handle(self, request):
        for continuation in request.getContinuations():
            abort = continuation.queryInterface(uno.getTypeByName("com.sun.star.task.XInteractionAbort"))
            if abort:
                abort.select()
                return


FILTERS = {
    "doc": ("MS Word 97", "docx", "Office Open XML Text", "writer8", "writer_pdf_Export"),
    "xls": ("MS Excel 97", "xlsx", "Calc MS Excel 2007 XML", "calc8", "calc_pdf_Export"),
    "ppt": ("MS PowerPoint 97", "pptx", "Impress MS PowerPoint 2007 XML", "impress8", "impress_pdf_Export"),
}


def props(**values):
    return tuple(PropertyValue(key, 0, val, 0) for key, val in values.items())


def run(directory, pipe, fmt, mode):
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    for _ in range(100):
        try:
            ctx = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
            break
        except NoConnectException:
            time.sleep(0.1)
    else:
        raise RuntimeError("Private Office process unavailable")
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    provider = ctx.ServiceManager.createInstanceWithContext("com.sun.star.configuration.ConfigurationProvider", ctx)
    cfg = provider.createInstanceWithArguments("com.sun.star.configuration.ConfigurationAccess",
                                              props(nodepath="/org.openoffice.Office.Common/Security/Scripting"))
    if not all(cfg.getPropertyValue(key) for key in (
            "BlockUntrustedRefererLinks", "DisableMacrosExecution", "DisableActiveContent")):
        raise RuntimeError("Private security settings unavailable")
    reader, ext, writer, odf, pdf = FILTERS[fmt]

    def load(name, selected_filter):
        component = desktop.loadComponentFromURL((directory / name).as_uri(), "_blank", 0, props(
            FilterName=selected_filter, Hidden=True, ReadOnly=True, Silent=True, AsTemplate=False,
            MacroExecutionMode=NEVER_EXECUTE, UpdateDocMode=NO_UPDATE, InteractionHandler=AbortInteractions()))
        if not component:
            raise ValueError("Office could not open the document")
        return component

    def export(document, name, selected_filter):
        document.storeToURL((directory / name).as_uri(), props(FilterName=selected_filter, Overwrite=False))

    try:
        if mode == "edited":
            edited = load("edited." + ext, writer)
            try:
                export(edited, "edited.pdf", pdf)
                if fmt == "ppt":
                    export(edited, "edited.odf", odf)
            finally:
                edited.close(True)
            return
        source = load("input." + fmt, reader)
        try:
            export(source, "converted." + ext, writer)
            with ZipFile(directory / ("converted." + ext)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 128 * 1024 * 1024:
                    raise ValueError("Oversized package")
                for entry in archive.namelist():
                    if any(s in entry.lower() for s in ("vbaproject", "activex", "/embeddings/", "/externallinks/")):
                        raise ValueError("Active content")
                    if entry.endswith(".rels") and any(r.get("TargetMode") == "External" for r in
                                                        ElementTree.fromstring(archive.read(entry))):
                        raise ValueError("External link")
            if mode == "verify":
                export(source, "before.odf", odf)
                export(source, "before.pdf", pdf)
        finally:
            source.close(True)
        if mode == "verify":
            converted = load("converted." + ext, writer)
            try:
                export(converted, "after.odf", odf)
                export(converted, "after.pdf", pdf)
            finally:
                converted.close(True)
    finally:
        desktop.terminate()


if __name__ == "__main__":
    run(Path(sys.argv[1]), *sys.argv[2:])
