# Version and license manifest

Recorded on 2026-12-31. "Used" means code from it runs in this pilot.

| Component | Pinned version or commit | License | Status in this slice |
|---|---|---|---|
| Company OS pilot (this directory) | this repository | MIT (same as the host repository) | Used |
| Python standard library | 3.11+ (tested on 3.13.18) | PSF-2.0 | Used; no third-party packages |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | v1.1.2, commit `932ca7f918800d141232facbfdbbed7cbafcdc64` | MIT, Copyright (c) 2025 Nous Research | Installed; probed read-only; not executing roles yet |
| [Paperclip](https://github.com/paperclipai/paperclip) | commit `bc7a3e0f0a97304992de2c93da8091cd0839412b` | MIT, Copyright (c) 2025 Paperclip AI | Not installed. Hermes adapter package found at `packages/adapters/hermes` |
| [Ollama](https://github.com/ollama/ollama) | commit `41fe6e017997178532a0ff4420bdc93f1cf95f7f` | MIT, Copyright (c) Ollama | Not installed; client code untested live |
| [Hindsight](https://github.com/hindsightai/hindsight) | commit `37c5a45dd2dcba511d8e00ac9e5bf76522b60e58` | MIT, Copyright (c) 2025 Vectorize AI, Inc. | Not used |
| [Hermes Agent Self-Evolution](https://github.com/NousResearch/hermes-agent-self-evolution) | commit `576d66452913de22a5fae50978bd38a80ae03bd8` | MIT, Copyright (c) 2026 Nous Research | Not used |
| [AzureAgentForge](https://github.com/mrobinson2/AzureAgentForge) | commit `71cf7502c591feeb376cdd556bf49c1217b6d39c` | MIT, Copyright (c) 2026 AzureAgentForge contributors | Not used; ideas only (smoke test, retry limits, cost controls) |
| Local model (for example Qwen) | none selected | **Not reviewed** — model licenses differ from code licenses | Not used |

Commits for components that are not installed are the default-branch heads observed on the
date above. They are a starting pin, not a tested release: nothing from them has been run here.
