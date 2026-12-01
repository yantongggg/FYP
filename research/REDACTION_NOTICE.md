# Pre-publication redaction notice (2026-12-01)

Before this branch was first published, its five research commits were rewritten. The rewrite only redacted:

1. **NUAA download links.** The NUAA Photograph Imposter Database licence forbids redistributing the data or the
   download link. The Google Drive links and the download-page URL, recorded as dataset provenance, were replaced
   by a "withheld" note. To obtain the database, use the official NUAA page cited in Tan et al., ECCV 2010.
2. **Local identity.** The local user path (`/Users/<user>`) and host name (`<host>`) in run logs and environment
   files.

Nothing else changed. Code, scores, labels, partitions, metrics, figures and commit messages are identical to the
pre-redaction commits. Each affected run directory has a `REDACTION.json` listing the SHA-256 of every changed file
before and after redaction. `manuscript_metrics.json` source hashes were updated to the published files.
`code_fingerprint.json` keeps the pre-redaction hash of `configs/experiment.json`, because it records the code as it
was executed; that file's pre-redaction hash appears in `REDACTION.json`. The original, unredacted history is held
privately by the authors and is not published.

## Commit hash mapping

Commit messages and documents written before the rewrite cite the pre-redaction hashes. They correspond to:

| Pre-redaction (cited in text) | Published | Content |
|---|---|---|
| `09b0f37` | `68096ec` | V1 pipeline and run |
| `c609419` | `d36edc0` | V2 evidence (documents the login-mode defect before the fix) |
| `82f9836` | `28d0476` | login-mode liveness fix |
| `f05fcf1` | `f694e08` | **V3 authoritative evidence** (tag `research-v3-evidence`) |
| `db1b79e` | `33c7e54` | linked-session protocol 2.0 audit (tag `research-protocol-v2`) |

The authoritative V3 run directory is `results/runs/20261201T005525Z_f4865358`.
