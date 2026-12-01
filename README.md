# LiteLLM timeout normalization study

This study exercises the pinned LiteLLM Python SDK through its public
\`completion\` and \`acompletion\` entry points. In-memory HTTPX transports inject
read and connect timeouts and a synthetic HTTP 400. The timeout cases expect
\`litellm.Timeout\` and the HTTP 400 cases expect \`litellm.BadRequestError\`.
The negative control changes the expected exception to the OpenAI SDK's
timeout class and verifies that those expectations fail.

## Source and runtime

Use a detached checkout of [LiteLLM at 5d5e368](https://github.com/BerriAI/litellm/commit/5d5e3685c1d52841082c199a88f8190f35e7be9b).
Its package metadata declares \`1.109.0\`. The later
[\`v1.109.0\` release tag](https://github.com/BerriAI/litellm/releases/tag/v1.109.0)
is a different commit. The study imports the pinned source directly. The
[upstream license at that pin](https://github.com/BerriAI/litellm/blob/5d5e3685c1d52841082c199a88f8190f35e7be9b)
covers the LiteLLM dependency.

Use an existing Linux Python environment with the pinned source's SDK
dependencies already provisioned. The historical environment used Python 3.11,
OpenAI 3.41.0, and HTTPX 0.28.1. See the pinned LiteLLM package metadata for its
other dependencies. Pass the interpreter and the dependency directory for the
same Python version. The runner reads the checkout and dependency directory
and starts a new Linux network namespace. Linux must permit user and network
namespaces. A failure to establish isolation stops the runner.

\`\`\`sh
bash run-offline.sh /path/to/pinned/litellm /path/to/python /path/to/site-packages
\`\`\`

The transport uses a reserved invalid hostname, a synthetic key and disabled
client retries. It sends no provider requests. The test retains the original
inline executor to control async scheduling. The empty native import fallback
supplies no behavior. The pinned chat-completion route uses Python. The cases
cover exception mapping under controlled scheduling. They do not measure real
timeouts, concurrency, or live-provider behavior.

The study code was originally recorded on October 31, 2026, by Roy Harden.
