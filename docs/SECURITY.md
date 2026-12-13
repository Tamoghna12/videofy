# Security design and threat model

## Trust boundaries

- Project recipes and media are trusted local inputs. Videofy is not an isolation boundary for hostile files.
- FFmpeg/FFprobe are privileged native parsers and must be kept patched.
- Wikimedia audio acquisition crosses the network boundary.
- Voice models and GPU runtimes are third-party supply-chain components.

## Implemented controls

- YAML uses `safe_load`.
- Subprocesses receive argument arrays; shell interpolation is not used.
- Frame rates use `fractions.Fraction`; metadata is never passed to `eval`.
- Probe errors fail closed instead of returning fabricated dimensions or durations.
- Downloads require HTTPS, enforce an allow-list through redirects, cap size, support SHA-256 pins, write temporary files, flush them, and publish atomically.
- Secrets, local environment files, raw media, deliverables, logs, and caches are ignored by Git.
- Optional OpenCV and AI dependencies are imported lazily, reducing unnecessary attack surface.
- CI runs dependency auditing, Bandit, CodeQL, and automated dependency updates.

## Residual risks

- Native media parsers may contain vulnerabilities. Run current stable FFmpeg builds and avoid untrusted media.
- Existing remote catalog entries rely on TLS and host allow-listing until each asset receives a committed SHA-256 value.
- GPU drivers and local TTS model code execute outside Python's security boundary.
- Output paths are user-controlled. Run under a dedicated non-administrator account with least filesystem privilege.
- The tool is not suitable for a public upload service without container isolation, resource limits, malware scanning, and strict path confinement.

## Secure operating guidance

- Use a dedicated virtual environment and non-admin account.
- Keep raw media read-only when practical.
- Do not place secrets in recipes or voiceover text.
- Review license metadata before publishing downloaded audio.
- Run `python -m pip_audit -r requirements.txt` and the test suite before a release.
- Keep deliverables and backups outside the repository.

## Incident response

1. Stop affected render jobs and preserve the recipe, logs, dependency versions, and suspicious media hash.
2. Do not redistribute generated artifacts until impact is understood.
3. Patch or remove the affected dependency/input and run security plus render gates.
4. Rotate any credentials exposed through local environment configuration.
5. Document the root cause and add a regression test before resuming production.
