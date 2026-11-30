"""Current-turn boundaries between editing an attachment and creating a derivative."""

import re
import unicodedata
from pathlib import Path

from neveai.utils.generated_files import FORMAT_ALIASES, MIME_TYPES, GeneratedFileError


class EditClarification(GeneratedFileError):
    """No deliverable was produced. Pass the constraint to dialogue, not as a reply."""

    @property
    def dialogue_context(self):
        return str(self)


class MacroScopeClarification(EditClarification):
    # Keep str(error) backwards compatible without priming the model with the legacy reply.
    dialogue_context = "No specific, verifiable VBA modification has been established for this workbook."


def _instruction(prompt):
    text = unicodedata.normalize("NFKD", str(prompt or "")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    # Quoted replacement operands are data, not output instructions.
    text = re.sub(r'''```[\s\S]*?(?:```|$)|`[^`]*`|"[^"]*"|\u201c[^\u201d]*\u201d|'[^']*' ''',
                  " literal ", text, flags=re.X)
    return " ".join(text.split())


_EDIT = (r"melhor\w*|aprimor\w*|aperfeico\w*|otimiz\w*|refator\w*|revis\w*|"
         r"corrij\w*|corrig\w*|ajust\w*|alter\w*|edit\w*|modifi\w*|atualiz\w*|"
         r"reescrev\w*|reformul\w*|substitu\w*|troqu\w*|remov\w*|apagu\w*|exclu\w*|"
         r"preench\w*|format\w*|padroniz\w*|centraliz\w*|improve|enhance|optimi[sz]e|"
         r"refactor|revise|correct|update|rewrite|replace|delete|polish|fix|"
         r"coloque|colocar|insira|inserir|inclua|incluir|adicione|adicionar|acrescente|acrescentar|insert|append|add|put")
_LEAD = (r"^(?:(?:por favor|please|voce pode|pode|poderia|quero(?: que(?: voce)?)?|"
         r"preciso(?: que(?: voce)?)?|gostaria (?:de|que)|can you|could you)[, :]+)*")


def edits_attachment(prompt):
    text = _instruction(prompt)
    return bool(re.match(_LEAD + rf"(?:{_EDIT}|deixe|torne)\b", text)
                or re.match(r"^(?:(?:a|o|ess[ea]|est[ea]|the|this)\s+)?(?:macro|planilha|documento|arquivo|apresentacao|workbook|document)\s+"
                            r"(?:precisa|deve|needs|should)\b", text)
                or re.match(rf"^(?:na?|no|in the)\b[^.!?]{{0,100}}[,;:]\s*(?:{_EDIT})\b", text))


def explicit_source_edit(prompt):
    """Only bypass classification for commands tied to an attachment or a literal edit."""
    from neveai.utils.document_edit_planner import (
        parse_anchored_insertion, parse_quoted_replacement, requests_last_paragraph_removal,
    )
    from neveai.utils.officeagent import tracked_request
    text = _instruction(prompt)
    if not edits_attachment(prompt):
        return False
    if parse_anchored_insertion(prompt) or requests_last_paragraph_removal(prompt):
        return True
    if re.search(r"\b(?:sem|nao|without|don't|do not)\s+(?:editar|alterar|modificar|salvar|edit|modify|save)\b", text):
        return False
    if parse_quoted_replacement(prompt):
        return True
    try:
        if tracked_request(prompt):
            return True
    except GeneratedFileError:
        return True  # Let the document planner explain the unsupported revision.
    return bool(re.search(
        r"\b(?:arquivo|documento|planilha|apresentacao|anexo|paragrafo|celula|cabecalho|rodape|"
        r"file|document|spreadsheet|attachment|workbook|paragraph|cell|header|footer)\b",
        text,
    ))


def output_destination(prompt):
    """Only a positive output direction, not any mention of a format in the request."""
    text = _instruction(prompt)
    aliases = {**FORMAT_ALIASES, "word": "docx", "excel": "xlsx", "powerpoint": "pptx"}
    matches = list(re.finditer(
        r"\b(para|como|em|to|into|as|in|gere|crie|produza|entregue|devolva|generate|create)\s+"
        r"(?:(?:um|uma|o|a|an?|the|arquivo|file|documento|planilha|apresentacao|formato|format|do|de)\s+)*"
        r"\.?([a-z][a-z0-9+]*)\b", text
    ))
    # "Crie um PDF sobre como converter ... para CSV" asks for the first
    # container. A conversion command, on the other hand, names its target last.
    for m in (matches if re.match(_LEAD + r"(?:crie|gere|create|generate)\b", text) else reversed(matches)):
        direction, word = m.groups()
        token = aliases.get(word, word)
        if token not in MIME_TYPES:
            continue
        # "sem converter para PDF" is not a request for PDF.
        clause = re.split(r"[,;.!?]|\b(?:mas|but)\b", text[:m.start()])[-1]
        if re.search(r"\b(?:sem|nao|not|never|without)\b[^,;.!?]{0,50}$", clause):
            continue
        if direction in {"em", "in"} and word in {"excel", "word", "powerpoint", "python", "javascript", "typescript"}:
            if not re.search(r"\b(?:export\w*|salv\w*|save|convert\w*|entreg\w*|devolv\w*|gere|crie|relatorio|resumo|report|summary)\b", clause):
                continue  # Application/language of the original, not a target container.
        return token
    return ""


def derivative_requested(prompt):
    text = _instruction(prompt)
    # A source-reading preamble is common; match the actual request for a new
    # artifact, not a mention of a report inside instructions to edit a macro.
    artifact = r"(?:relatorio|resumo|analise|parecer|documentacao|guia|report|summary|documentation)"
    deliverable = re.search(
        rf"\b(?:prepare|preparar|monte|produza|faca|gere|gerar|crie|criar|escreva|quero|create|generate|write)"
        rf"\s+(?:(?:um|uma|o|a|an?|the|novo|nova|breve)\s+)*{artifact}\b", text
    )
    conversion = re.search(r"\b(?:convert\w*|transform\w*|export\w*|salv\w*|save)\b", text)
    if not edits_attachment(prompt):
        for request in (deliverable, conversion if output_destination(prompt) else None):
            if request and not re.search(r"\b(?:nao|sem|not|without)\b[^,;.!?]{0,50}$", text[:request.start()]):
                return True
    return bool(re.match(_LEAD + r"(?:resum\w*|expli\w*|analis\w*|avalie|descrev\w*|"
                         r"compar\w*|extra\w*|liste|documente|summari[sz]e|explain|analy[sz]e|"
                         r"qual|quais|quanto\w*|como|onde|quando|what|how|which)\b", text)
                or re.match(_LEAD + r"(?:convert\w*|transform\w*|export\w*|salv\w*|save)\b", text)
                and output_destination(prompt)
                or re.match(_LEAD + r"(?:crie|gere|faca|produza|escreva|monte|prepare|create|generate|write)\b", text)
                and (output_destination(prompt) or re.search(
                    r"\b(?:relatorio|resumo|analise|parecer|documentacao|guia|report|summary|documentation)\b", text)))


def macro_scope_question(formats):
    return (
        "Qual rotina da macro deve mudar e qual resultado voc\u00ea espera? "
        "Se deseja um relat\u00f3rio separado, indique o formato."
    )


def enforce_attachment_plan(prompt, attachments, plan):
    """Treat a model/fallback plan as a suggestion, not authorization for another artifact."""
    from neveai.utils.macro_workbooks import FORMATS, macro_action

    names = [f.get("name") or f.get("filename") or (f.get("file") or {}).get("filename") or ""
             for f in [*(attachments or []), *(plan.get("source_payloads") or [])] if isinstance(f, dict)]
    formats = FORMATS.intersection(Path(n).suffix.lower()[1:] for n in names)
    if not formats:
        return
    action = macro_action(prompt)
    if action or plan.get("macro_action"):
        if not action or plan.get("macro_action") != action or formats != {plan.get("output_format")}:
            raise MacroScopeClarification(macro_scope_question(formats))
        return
    if not derivative_requested(prompt) or edits_attachment(prompt):
        raise MacroScopeClarification(macro_scope_question(formats))
    dest = output_destination(prompt)
    if dest in FORMATS:
        raise EditClarification("A convers\u00e3o para uma nova pasta com VBA n\u00e3o \u00e9 suportada. Deseja uma c\u00f3pia exata ou um relat\u00f3rio separado?")
    if dest or plan.get("output_format") in FORMATS:
        dest = dest or "docx"
        plan.update(output_format=dest, edit_mode="rebuild",
                    filename=f"{Path(plan.get('filename') or 'Resultado').stem}.{dest}")
