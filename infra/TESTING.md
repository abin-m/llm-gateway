# Testing

Run these checks on your laptop before you deploy a change. The automated tests cover the API, authentication, key limits, the public routes, HTTPS, network isolation, logs and restarts. The checks below need a browser or delete data, so they stay manual.

## Automated tests

Start the stack, run the tests, then stop it:

```sh
python3 infra/setup_local.py up
uvx pytest
python3 infra/setup_local.py down
```

The tests take about two minutes once the model is loaded. CI runs them on every pull request. Each test in [tests/test_stack.py](../tests/test_stack.py) names what it checks and the result it expects.

## Manual checks

The commands use Podman. With Docker, replace `podman` with `docker`. Create a key for these checks with `python3 infra/setup_local.py key`.

### Chat page

Open `https://localhost:<HTTPS_PORT>` in a browser and accept the certificate warning. `HTTPS_PORT` is in `.env.local`.

| Step | Expect |
|---|---|
| Paste the key, select Connect | The status shows "Connected, 1 model(s)" and `qwen` is selected |
| Send "Say hello in five words." | The reply appears word by word, not all at once |
| Send a follow-up: "Now in French." | The reply uses the earlier message, so the conversation is kept |
| Select New chat | The messages disappear |
| Select Forget key | The key box empties and Send is disabled |
| Close the tab and open the page again | The key box is empty |
| Paste `sk-wrong`, select Connect | "Could not connect: Invalid or expired API key." |
| Open the browser console | No Content Security Policy errors |

### Admin UI

Open `http://localhost:<ADMIN_PORT>/ui`.

| Step | Expect |
|---|---|
| Log in as `admin` with `UI_PASSWORD` from `.env.local` | The dashboard opens |
| Log in as `admin` with the master key as the password | Login fails |
| Open Virtual Keys | The keys you created are listed, with their usage |

### Reset

| Check | Command | Expect |
|---|---|---|
| Reset removes everything | `python3 infra/setup_local.py reset`, then `podman volume ls \| grep llm-local` | No volumes are listed, and `.env.local` is gone |
