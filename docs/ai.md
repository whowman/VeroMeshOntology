# Language models in VeroMesh

Status: the model connection is built (Administration > AI model; `service/src/veromesh/aimodels.py`).
Nothing in VeroMesh calls the model yet: reading documents is still done by rules (`documents.py`),
and a model reader comes next, measured against them first.

## VeroMesh brings no model of its own

An administrator points VeroMesh at an endpoint that speaks the OpenAI-compatible API
(`/v1/models`, `/v1/chat/completions`). That is almost every way an organization runs models today:

| Where the model runs | Examples | When it fits |
| --- | --- | --- |
| The customer's AI gateway | Iterate.ai AgentWatch, Azure OpenAI behind a private endpoint, LiteLLM | The customer already governs models (allowlists, data loss prevention, budgets, audit); VeroMesh is one more application behind it |
| An inference server in the customer's network | Iterate.ai Lifeboat, vLLM, Ollama | No gateway yet, or the model must run beside VeroMesh; Lifeboat and vLLM for production, Ollama for a laptop or a demo |
| A model service the customer contracts for | OpenAI, Anthropic, Google | Where the customer's policy allows documents to leave its network |

The key, if any, comes from the install's secrets (`api.ai.existingSecret` in the Helm chart, as
`VEROMESH_AI_API_KEY`), never from the setting. The setting and every change to it are on the
decision log.

Whatever the model proposes is a candidate like any document's: assessed for fit, held under a
source of category `document` that ranks below every system of record, and waiting for its owner's
attestation. An agent's decision check never reads what is not attested.

## Where a model comes from

Every model name the endpoint offers, and the one chosen, is placed against a catalogue: who made
it, where they are based, under what licence, and how VeroMesh regards it.

| Status | Meaning | Examples |
| --- | --- | --- |
| VeroMesh reference | What VeroMesh is built and tested on, and would deploy to a customer | OpenAI gpt-oss (Apache-2.0), IBM Granite (Apache-2.0) |
| Allowed | Known, of acceptable origin; the licence fits VeroMesh's policy, or it is a service the customer contracts for | Mistral, Microsoft Phi, OLMo; GPT, Claude, Gemini as services |
| Read its licence | Of acceptable origin, under terms of its own | Meta Llama, Google Gemma, NVIDIA Nemotron, Cohere's open weights |
| Developer based in China | Allowed: the customer may choose it. VeroMesh warns, asks the administrator to confirm, and records the choice and the warning on the decision log. VeroMesh never builds on these or deploys them | Qwen, DeepSeek, GLM, Kimi, MiniMax, Yi, Baichuan, InternLM, Hunyuan, ERNIE, Doubao, Step |
| Origin unknown | The name does not say: check the model card (its developer and its base model) | A deployment renamed by a gateway |

A name is matched by its words, so a fine-tune that names its base is placed by it
(`DeepSeek-R1-Distill-Llama-8B` is a DeepSeek model). A gateway can rename models, so the gateway's
own allowlist and the customer's procurement remain the controls; VeroMesh's catalogue is a warning
and a record. *Check connection* also compares the model the endpoint says answered with the one
asked for.

## A model trained for VeroMesh (later)

If off-the-shelf models do not read documents well enough, measured against the rules on an
evaluation set from the test harness (documents with known right answers, no customer data), VeroMesh
would train a small model for it: a LoRA adapter on a reference model (Granite first), served by
whatever already serves that base (vLLM, Lifeboat). VeroMesh then ships part of the product as model
weights, with a version, a signature, a model card and an evaluation result, and the decision log
records the version behind every fact it proposes.
