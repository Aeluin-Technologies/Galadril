# Judicial proceedings

Install `contentieux_judiciaire` with the exact Law foundation version
declared in [plugin.json](plugin.json). See the [ontology publication
order](ontologies/README.md). The administrative distribution is optional. Neither reviewer requests
external tools or templates. A separately installed default MCP provider
may still be visible to the host chat outside the sealed reviewer.

| Project context | Accepted aliases | Review of shared exhibits |
| --- | --- | --- |
| `contentieux_judiciaire.judiciaire` | `judiciaire`, `law.judiciaire` | [Civil acts and claims](skills/judiciaire/README.md) |
| `contentieux_judiciaire.penal` | `penal`, `law.penal` | [Criminal procedure and attribution](skills/penal/README.md) |

Previously, Law registered both context names while its specialists
required the administrative context. Resolve legacy names through the
catalog before selecting a skill. Persist the canonical context for new
projects. Aliases do not migrate existing records or grant access.

Each branch now exposes one sealed Scribe reviewer for an inventory of
explicitly shared exhibits. Use a single skill without an implementation
or other tools. The host must authorize pseudonymized inputs. Without an
approved projection the review is unavailable. The inventory is a draft
for human verification. Neither branch includes a complete litigation
workflow, filing generator, deadline engine or specialist team.

Run `//plugins/tests:judicial_contexts_test` on BuildBuddy to check
independent discovery, aliases, privacy and cross-branch exclusion. The
test does not execute inference or certify pseudonymization.
