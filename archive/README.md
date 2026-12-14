# Historical source archive

All existing application work is grouped here while VIOLETT 2.0 awaits
development. This organization preserves source content, distinct variants,
and Git history.

| Folder | Preserved project |
| --- | --- |
| [violett-1.0/](violett-1.0/) | The complete former repository-root application and its supporting projects. |
| [iris-original/](iris-original/) | The original macOS IRIS snapshot imported in pull request #1. |

## VIOLETT 1.0 navigation

All paths below are inside [violett-1.0/](violett-1.0/).

| Path | Contents |
| --- | --- |
| [violett/](violett-1.0/violett/) | Application package and assistant engines. |
| [main.py](violett-1.0/main.py), [violett_server.py](violett-1.0/violett_server.py) | Original terminal and server entry points. |
| [apps/prime-desktop/](violett-1.0/apps/prime-desktop/) | PRIME desktop application. |
| [tools/prime_host/](violett-1.0/tools/prime_host/), [tools/](violett-1.0/tools/) | Host management, GENESIS regression/rollout/voice tools, and other utilities. |
| [g2_bridge/](violett-1.0/g2_bridge/) | G2 bridge utilities and mobile interface. |
| [experiments/voice/](violett-1.0/experiments/voice/) | Voice experiments and supporting scripts. |
| [tests/](violett-1.0/tests/) | Existing regression suites. |
| [docs/](violett-1.0/docs/), [violett_v8_handoff/](violett-1.0/violett_v8_handoff/) | Design notes, historical code copies, reviews, and handoff material. |
| [archive/iris/](violett-1.0/archive/iris/) | Earlier Iris artifacts carried by VIOLETT 1.0. |
| [assets/](violett-1.0/assets/), [models/converter/](violett-1.0/models/converter/) | Artwork and the preserved converter configuration. |

PRIME, GENESIS, G2, and the voice work stay within the VIOLETT 1.0 tree
because they share its modules, tools, assets, or directory assumptions.
Run historical commands from that project directory.

## Preservation notes

- This cleanup moves the former VIOLETT repository-root tree into
  `archive/violett-1.0/`. Its internal `archive/`, `docs/`, and other folders
  retain their relative positions. The former root README is preserved as
  `violett-1.0/README.original.md`.
- The previous `legacy/iris-original/` snapshot is now `iris-original/`.
  Every file is unchanged, and its existing hash manifest remains valid.
  Its migration audit describes the original import location and tests.
- Historical duplicate files remain in their original project context.
  Some documentation copies differ from the runtime modules despite sharing
  names; collapsing those files would lose distinct implementations.
- The repository-root ignore rules remain in place. A byte-identical copy
  is also kept inside VIOLETT 1.0 so its original path-specific runtime,
  credential, and personal-data exclusions still apply after relocation.
- No existing source file is refactored, no engines are merged, and no
  VIOLETT 2.0 implementation is introduced by this cleanup.

The source before this reorganization is preserved at Git commit
`fd0b454` (the merge of the IRIS import). Use Git history to inspect the
former root layout or the original migration pull request.
