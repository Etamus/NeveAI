# Word tracked revisions in Ferramentas

Attach one DOCX and request, for example, `Substitua "rascunho" por "final" com controle de alteracoes.` or `Replace "draft" with "final" using Track Changes.` Open the result in Word to accept or reject the revision. The original attachment is not updated.

This route supports one unique literal in a body paragraph made of plain text runs. The target may span several styled runs. Word session IDs and run formatting are preserved and checked against the original; rejecting the revision restores the deleted fragments with their original formatting. Fields, tables, headers and multiple tracked replacements in a single request are not supported. Ordinary edits still use NeveAI's preserving editor. A recognized but unsupported tracked edit fails rather than silently making a direct edit.

## Installation

The standard backend requirements install the pinned runtime on compatible Windows and macOS machines. The hash-pinned procedure below also works for manual repair and for supported Linux hosts (the installer cannot assume a glibc version on Linux).

Run this from the repository root **with the backend Python environment active**:

```sh
python -m pip install --index-url https://pypi.org/simple --no-deps -r backend/requirements-officeagent.txt
```

The separate requirements file pins the six [officeagent-mcp 1.3.2 PyPI wheels](https://pypi.org/project/officeagent-mcp/1.3.2/#files) by SHA-256. No Office or separate .NET installation is required. Supported wheel platforms: Windows x64/Arm64, macOS 15+ Intel/Apple silicon, Linux glibc 2.27+ x64/Arm64. On other platforms skip this step; normal setup and other tools do not depend on it. No package installation or network fallback occurs during chat.

The backend starts the installed executable by absolute path over stdio with a deadline. Its only storage connection is a temporary directory containing a copy of the authorized attachment. No MCP tool catalog, executable path, plan JSON, storage credentials or file paths are exposed to the model. A matching commit receipt and independently verified tracked runs are required. Only those runs enter the original package; the SDK's rewritten styles, settings and other parts are discarded.

[OfficeAgent.NET](https://github.com/ilia-sokolov/OfficeAgent.NET) is MIT licensed. The installed distribution carries the upstream notice in `officeagent_mcp-1.3.2.dist-info/licenses/LICENSE`. NeveAI does not vendor or redistribute the executable.
