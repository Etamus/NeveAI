# Legacy binary Office attachments

The production path never downloads or discovers an executable on PATH. XLS reading
uses xlrd (cached scalar values only). DOC/PPT reading and all native conversions
require the optional private Windows x64 runtime. From the repository root, run
`powershell -File scripts/prepare_legacy_office.ps1` to provision it explicitly.
This verifies the official LibreOffice 26.8.3 MSI against SHA-256
`0e6918c273eabbdbbd800ee0dacbbf130a14c13c2e4cec861b06dd59e015bf94`
and Authenticode, then extracts a project-local administrative image, not a system
installation. No registration, COM automation, PATH change or service restart.

Each Office operation has its own temporary input copy, profile, random local
pipe, output directory and deadline. Documents open hidden and read-only with
NEVER_EXECUTE and NO_UPDATE. The worker checks the effective settings blocking
macros, active content and untrusted links before loading any file. Embedded
storages and unusual OLE streams are refused. This is not an OS sandbox.

## Independently checkable fixtures

The original hashes and fixed-width replacements are recorded in
`scripts/test_files_matrix_live.py`. Padding is part of the seeded source;
compare visible text separately from insignificant trailing display whitespace.

* **simple.doc**: one body paragraph, no tables or pictures, one US Letter
  page (612 x 792 pt), portrait; margins top/bottom 72 pt, left/right 90 pt.
  Normal paragraph, Times New Roman 10 pt, black, regular. The seeded code
  pair replaces the sentence, not the paragraph mark.
* **Simple.xls**: three visible sheets in order: Sheet1, Sheet2, Sheet3.
  Only Sheet1!A1 is populated, as text, originally `replaceMe`; the other two
  sheets must still exist and be empty. No formulas, merges, comments or
  hyperlinks; 1900 date system. The cell renders in Arial 10 pt.
* **basic_test_ppt_file.ppt**: two active slides, 720 x 540 pt. Old edit
  records also contain the first title: do not count them as slides or edits.
  Slide 1: title is the seeded pair; subtitle paragraphs are
  `This is a test subtitle` and `This is on page 1`; notes
  `These are the notes for page 1`. Slide 2 title:
  `This is the title on page 2`; three separate bullet items:
  `This is page two`, `It has several blocks of text`,
  `None of them have formatting`. Notes:
  `These are the notes on page two, again lacking formatting`.
  Title boxes are at (1.905, 5.917) and (1.270, 0.761) cm; body boxes at
  (3.810, 10.795) and (1.270, 4.445) cm. Rendered titles Arial 44 pt,
  bodies Arial 32 pt. The reference conversion on this host changes glyph
  bounds by up to 2.53 pt on slide 2; that is a refusal, not a pass.
  Specifically, in `ppt-001`, the source slide 1 internal name is still
  `This is a test title`, distinct from its seeded visible title. The private
  converter substitutes the padded visible title for the internal name. On
  untouched slide 2, 37 glyphs drift by more than 1 pt and 16,414 black/white
  pixel classifications differ at 144 dpi (PyMuPDF grayscale, threshold 128).

## Scope of the check

For a single source and explicitly requested native counterpart, verify a real
binary-to-OOXML export before applying any literal edit. Check supported ODF
body structures, independent BIFF/OOXML cell inventory for XLS, and source vs
reopened rendering: same page count/size, drawings, glyphs, fonts, sizes and
colors; maximum 1 pt glyph-bound displacement. PPT also requires unchanged
slide/notes text, placeholder roles, list depth and geometry within 0.002 cm.
The edited copy is re-rendered and its visible text checked for exactly the
requested changes; unchanged pages must render identically. No promise of binary
identity, historical revisions, application metadata, arbitrary Office features,
or identical rendering in a different Office installation or with other fonts.
No text-to-document fallback on verification failure.

## Bounded PPT repair experiment

`scripts/probe_legacy_ppt_repair.py <input.ppt>` uses only the private runtime
and deletes its candidate on exit. It preserves the existing presentation order,
shape tree and runs, writes source page names to `p:cSld/@name`, and fits at
most one DrawingML spacing value per uniquely matched single-line run. There
is no second attempt and no publishing path. On seeded `ppt-001` the stored
names are correct, but Impress uses the visible first title when reopening.
Slide 2 improves from 37 glyphs outside the 1 pt limit (max 2.528 pt) to six
(max 1.120 pt). Neither the structural nor the render check passes. Production
retains the refusal and checks slide identities again after localized PPT edits.
