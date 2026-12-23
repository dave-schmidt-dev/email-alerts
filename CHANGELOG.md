# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `uv sync` now installs pytest from a `dev` dependency group, with a committed `uv.lock`.
- A log line when a send waits for another `email-alert` process to release the state lock.

### Security

- SMTP rejections are logged and queued with only the reply code and enhanced status code. The
  server's reply text, which can quote the message or the login attempt, is no longer recorded.

### Removed

- GitHub Actions CI workflow. Local pre-commit and pre-push hooks are the only gate.
