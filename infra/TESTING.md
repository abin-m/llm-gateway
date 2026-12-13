# Local test plan

Run these checks on your laptop before you deploy a change. They cover the chat page, the API, authentication, key limits and the security settings. A full pass takes about 15 minutes once the images are downloaded.

Each check lists a command and the result to expect. If a result differs, stop and find out why before you deploy.

The commands use Podman. With Docker, replace `podman` with `docker`.

## Set up

Start the stack and note the API key it prints:

```sh
python3 infra/setup_local.py up
```

In the terminal you test from, load the local settings and set a few shortcuts. Paste the key from the output in place of `sk-...`:

```sh
set -a; . ./.env.local; set +a
B=https://localhost:$HTTPS_PORT        # public address, through Caddy
A=http://127.0.0.1:$ADMIN_PORT         # admin address, local only
KEY=sk-...                             # the key setup_local.py printed
code() { curl -sk -o /dev/null -w '%{http_code}\n' "$@"; }
dc() { podman compose -p llm-local --env-file .env.local "$@"; }
```

`code` prints only the HTTP status. `dc` runs compose against the local stack.

## 1. Services start

| Check | Command | Expect |
|---|---|---|
| All services running | `dc ps -a` | `caddy`, `litellm`, `ollama` and `db` are up. `litellm` and `db` show `healthy`. `ollama-pull` exited with code 0. |
| No restart loops | `dc ps -a` again after a minute | The up time keeps growing for every service |

## 2. Chat page

Open `https://localhost:<HTTPS_PORT>` in a browser and accept the certificate warning.

| Step | Expect |
|---|---|
| Paste `KEY`, select Connect | The status shows "Connected, 1 model(s)" and `qwen` is selected |
| Send "Say hello in five words." | The reply appears word by word, not all at once |
| Send a follow-up: "Now in French." | The reply uses the earlier message, so the conversation is kept |
| Select New chat | The messages disappear |
| Select Forget key | The key box empties and Send is disabled |
| Close the tab and open the page again | The key box is empty |
| Paste `sk-wrong`, select Connect | "Could not connect: Invalid or expired API key." |
| Open the browser console | No Content Security Policy errors |

## 3. API

| Check | Command | Expect |
|---|---|---|
| List models | `curl -sk $B/v1/models -H "Authorization: Bearer $KEY"` | JSON listing `qwen` |
| Chat | `curl -sk $B/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' -d '{"model":"qwen","messages":[{"role":"user","content":"Hello"}]}'` | JSON with a reply in `choices[0].message.content` |
| Streaming | Same command with `"stream":true` added and `curl -skN` | Many `data:` lines, ending with `data: [DONE]` |

## 4. Authentication

| Check | Command | Expect |
|---|---|---|
| No key | `code $B/v1/models` | `401` |
| Wrong key | `code $B/v1/models -H 'Authorization: Bearer sk-wrong'` | `401` |
| Deleted key | Create a key with `python3 infra/setup_local.py key`, delete it in the admin UI under Virtual Keys, then call `/v1/models` with it | `401` |

## 5. Only inference is public

Each of these must return `404` through Caddy, even with the master key:

```sh
code $B/ui
code $B/docs
code $B/health
code $B/spend/logs
code -X POST $B/key/generate -H "Authorization: Bearer $LITELLM_MASTER_KEY"
```

## 6. Key limits

| Check | Command | Expect |
|---|---|---|
| Defaults apply | `curl -s -X POST $A/key/generate -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' -d '{}'` | `models` is `["qwen"]`, `rpm_limit` 20, `tpm_limit` 20000, `max_parallel_requests` 1, and `expires` is 30 days away |
| Ceiling enforced | `code -X POST $A/key/generate -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' -d '{"rpm_limit":1000}'` | `400` |
| Requests per minute | Send 22 short chats in a row (first command below) | 20 times `200`, then `429`. Only model calls count, so `/v1/models` never reaches the limit. |
| One request at a time | Run two long chats at once with the same key (second command below) | One `200` and one `429` |
| Overload refused | Run five long chats at once, each with its own key (fourth command below) | Two `200`, and three `429` within a second |
| Reply length capped | Ask for a long essay without `max_tokens` | `200`, and `usage.completion_tokens` is at most 1024 |
| Oversized reply refused | `code $B/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' -d '{"model":"qwen","max_tokens":100000,"messages":[{"role":"user","content":"hi"}]}'` | `429` straight away: the reply could exceed the key's token limit |
| Context set | `podman exec llm-local-ollama-1 ollama ps` after any chat | `CONTEXT` is 8192 |
| Full-context prompt accepted | `python3 benchmarks/usecases.py`, then read `summarise_5500_words` | `status` 200 |
| Long prompt refused | Send a prompt of about 9,000 tokens with the master key on `$A` (third command below) | `400` with `ContextWindowExceededError`, in under a second |

Use a new key for each of these checks, from `python3 infra/setup_local.py key`, so one check's limit does not affect the next.

22 short chats:

```sh
for i in $(seq 1 22); do
  code $B/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d '{"model":"qwen","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}'
done | sort | uniq -c
```

Two chats at once:

```sh
for i in 1 2; do
  code $B/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d '{"model":"qwen","messages":[{"role":"user","content":"Write 200 words about the sea."}]}' &
done; wait
```

A prompt over the context limit. The master key has no token limit, so the context check is the one that applies:

```sh
python3 -c 'import json; print(json.dumps({"model":"qwen","max_tokens":5,"messages":[{"role":"user","content":"word "*9000}]}))' |
  code $A/v1/chat/completions -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H 'Content-Type: application/json' -d @-
```

Five chats at once, one key each. The keys are made first, so the chats start together:

```sh
for K in $(for i in 1 2 3 4 5; do python3 infra/setup_local.py key | grep -o 'sk-[A-Za-z0-9_-]*' | head -1; done); do
  curl -sk -o /dev/null -w '%{http_code} %{time_total}s\n' $B/v1/chat/completions \
    -H "Authorization: Bearer $K" -H 'Content-Type: application/json' \
    -d '{"model":"qwen","max_tokens":300,"messages":[{"role":"user","content":"Write 200 words about the sea."}]}' &
done; wait
```

## 7. HTTPS and headers

| Check | Command | Expect |
|---|---|---|
| HTTP redirects to HTTPS | `code http://localhost:$HTTP_PORT/` | `308` |
| Security headers | `curl -skI $B/` | `strict-transport-security`, `content-security-policy` and `x-frame-options: DENY` are present. No `server` header. |
| Large request refused | `head -c 2000000 /dev/zero \| tr '\0' a \| code $B/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' --data-binary @-` | `413` |

## 8. Network isolation

| Check | Command | Expect |
|---|---|---|
| Database has no internet | `dc exec db wget -q -T 5 -O /dev/null https://example.com; echo $?` | A non-zero exit code |
| Ollama is not published | `dc port ollama 11434` | `:0` or nothing, meaning no host port |
| Admin port is local only | `dc port litellm 4000` | `127.0.0.1:<ADMIN_PORT>` |

## 9. No secrets or prompts in logs

Send a chat with a word you can search for, such as `zebra-test-42`, then:

| Check | Command | Expect |
|---|---|---|
| Key not in Caddy logs | `dc logs caddy \| grep -c "$KEY"` | `0` |
| Prompt not in LiteLLM logs | `dc logs litellm \| grep -c zebra-test-42` | `0` |

## 10. Admin UI

Open `http://localhost:<ADMIN_PORT>/ui`.

| Step | Expect |
|---|---|
| Log in as `admin` with `UI_PASSWORD` from `.env.local` | The dashboard opens |
| Log in as `admin` with the master key as the password | Login fails |
| Open Virtual Keys | The keys you created are listed, with their usage |

## 11. Restart and clean-up

| Check | Command | Expect |
|---|---|---|
| Data survives a restart | `python3 infra/setup_local.py down`, then `up`, then `code $B/v1/models -H "Authorization: Bearer $KEY"` | `200` with the same key |
| Reset removes everything | `python3 infra/setup_local.py reset`, then `podman volume ls \| grep llm-local` | No volumes are listed, and `.env.local` is gone |
