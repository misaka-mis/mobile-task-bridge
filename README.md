# Mobile Task Bridge

A small outbound-only GitHub PR inbox for Android/Termux. The public code runs against a **separate private repository and a dedicated PR**. It starts no local HTTP server and requires neither root nor ADB.

## Try it without a phone or account

Python 3.10+, standard library only:

```sh
python bridge.py demo
python -m unittest -v
```

The demo uses fake comments and a temporary file. Expect `DSH_PONG fresh` and `DSH_RESULT files 1`.

## Try on your own Android phone

1. Create a dedicated **private** GitHub repository and open a PR. Use GitHub CLI on Termux with authorization restricted to that repository and the permission needed to read the PR and write its comments. Don't put your token in this repo or in shell arguments.
2. Find the request sender's numeric GitHub user ID (not the login label): `gh api users/YOUR_LOGIN --jq .id`.
3. On Termux, start `python bridge.py listen --repo OWNER/REPO --pr 1 --sender-id 123456`. First startup records existing comments without processing them. Send a **new** PR comment, `DSH_PING hello1`, from the configured account. The reply should be `DSH_PONG hello1`. The bridge polls about every 30 seconds plus API time.
4. Optional: after granting Termux normal shared-storage access, enable `--pdf-count` and send `DSH_TASK files1 PDF_COUNT_TODAY`. Only the number of direct regular PDF files whose modification date is today (phone local time) is returned. No filenames or contents are sent. Don't use sensitive filenames or personal data in comments.

## Scope and limits

Fixed actions only: no remote shell, LLM, arbitrary files, screen capture, game automation, or arbitrary Android control. Older comments, unapproved sender IDs, and comments already edited when read are ignored. Local SQLite records the cursor and request IDs. Retries check prior replies, but GitHub and SQLite have no shared transaction, so exactly-once delivery isn't guaranteed. Use a repository that stays private and restrict collaborators. GitHub retains comments; a later visibility change could expose old comments. The listener refuses further polling/writing once it sees the repo is not private; this is not protection against a simultaneous visibility change. Tests cover the offline workflow, not a real Termux-to-GitHub run of this release candidate.

中文：这是手机任务桥的最小版，只允许指定账号发送 PING 或（可选）统计当天 PDF 数量。公开的是代码，通信要另用私库。先跑离线 demo，不需要登录，也不会读取手机数据。
