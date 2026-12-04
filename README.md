# n8n-healthcheck

Point it at a self-hosted n8n instance. It reads health endpoints, metrics, config, Postgres, Redis and Kubernetes, and returns a report of what will break at scale and how to fix it. Read-only. No dependencies.

> Status: working, tested end to end against n8n 2.47 with Postgres 16, Redis 7 and Kubernetes. Not an official n8n project.

## What it does and what it never does

- **It only reads.** Nothing is changed on your instance, your database or your cluster.
- **It runs where you start it and contacts only what you point it at.** It contacts the n8n URL, the database, Redis, and the cluster of the kubectl context you choose.
- **The report and the file are sent nowhere.** There is no account, no upload and no telemetry.
- **You end with a report and one file, the environment profile, which you review and send yourself.** You can leave out any entry of it except the n8n version, which is always part of the file.

The profile never contains a secret, a host name, a URL, an IP address, a file path, an e-mail address, or a Deployment, namespace or registry name. A setting's value is written only when n8n documents the variable as a boolean, a number or one word of a fixed list; every other documented variable is listed as "set" without its value, and variables n8n does not document are counted, not named. Anything the tool cannot tell for certain is `unknown`, never guessed. The one text written as you type it is the optional reference.

**Deciding whether to allow it?** [What n8n-healthcheck does](docs/what-it-does.md) says what it reads, what it computes, what it writes and what it never does, with the test that holds each statement.

## Quick start

With Docker running, double-click `Start Health Check.command` (macOS), or run:

```bash
docker compose up -d --build
```

Then open http://localhost:8080. The page guides you through six steps. The interface listens on `localhost` only, has no login, and stores nothing.

Without Docker:

```bash
python3 -m n8n_healthcheck serve
```

Python 3.10+, standard library only. There is also a [command line](docs/usage.md#usage-command-line).

## What you get

- **The report**, in Markdown: a one-paragraph summary for non-technical readers, a score per area (scalability, reliability, performance, maintainability, security) and, for each finding, the evidence, the impact, the fix. It stays with you and quotes raw values as evidence.
- **The environment profile**: one JSON file of facts (n8n version, execution mode, replicas, database and queue figures, the n8n settings that are set), each marked as measured, unknown or withheld.
- **The call sheet**: made from the profile alone, an outline for the call with whoever runs the instance: what works well, what does not, what to improve, what was not assessed.

## Documents

- [docs/usage.md](docs/usage.md): the manual. Command line, Kubernetes, debug information, usage numbers, the profile, the web interface, the call sheet, the profile questions, the lab, development.
- [docs/what-it-does.md](docs/what-it-does.md): what the tool reads, computes, writes and never does.
- [docs/rules.md](docs/rules.md): what each rule reads and every sentence it can write.
- [docs/profile-format.md](docs/profile-format.md): the file format of the profile.
- [docker/README.md](docker/README.md): Docker details, Linux notes and how to reach services on your machine.
