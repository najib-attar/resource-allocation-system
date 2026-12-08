# Portable CDMCS evidence

| Evidence | Contents and provenance |
| --- | --- |
| [P5 application regression](software/regression-summary.json) | Three owned PostgreSQL shards. 923 discovered and executed, 922 passed, zero failures or errors and one expected Linux-executable-permission skip on Windows. |
| [P3/P5 acceptance witnesses](software/acceptance-witnesses.json) | Reviewed provisioning, workflow, restart, isolation and restore outcome counts transcribed without raw application logs. |
| [Edge summary](software/edge-summary.json) and [Chrome summary](software/chrome-summary.json) | Two P5 authenticated persistent-profile journeys, including refused and successful moves, physical replacement and post-journey database assertions. |
| [Picker](software/edge-01-participant-picker.png), [mobile recommendations](software/chrome-02-direct-mobile.png), [awaiting consent](software/edge-06-relocation-awaiting-consent.png), [replacement history](software/edge-07-physical-replacement-confirmed.png) | Screened P5 screenshots from the fictional workspace. |
| [P6 scientific archive](scientific/p6-evidence.zip) | Original design, seed/binary/environment manifest, 192 request records including native/oracle results, 512 scale samples, directory trials, aggregate JSON/CSV and four SVG/PNG figure pairs. The single archive holds this evidence once, with member checksums. |
| [P8 restricted summary](scientific/restricted/summary.json) and [selections](scientific/restricted/selections.csv) | Post-hoc filters on saved P6 scores and matched metrics. |
| [Archived matrix summary](historical/matrix_summary.json) and [verification record](historical/verification.json) | Standalone final-validation record from commit `e98549800636b3170e74c61c6a351dcb5f8f9fe4`. The historical matrix compared 291 scenarios with zero mismatched instances. |

The [software evaluation](../software-evaluation.md) and [scientific evaluation](../scientific-evaluation.md) explain environments, methods and reproduction commands. The [acceptance checklist](../final-acceptance.md) traces approved phase results and the remaining limits.

## Executable and evidence identity

| Artifact | SHA-256 |
| --- | --- |
| Reviewed Windows allocator | `a68cee7eab8cf12833548b64de7c8e290c8eda8688847e6043511864b1918485` |
| Canonical CDMCS executable | `3cccc1c373393c8fc4acf0f36d9e80edc787a613b27cf8143bd7a0884be55b5f` |
| Archived native timing harness | `262785281874202bc1203cd92cdd0df32816232382fec5c492342e50dfd5e861` |
| Original P6 ZIP | `e9c5eb0602cbf041d52cf4c393ffb971eafda1ec150b7f90494edfbd9e36d085` |

The [portable checksum list](SHA256SUMS.txt) covers the payloads in this directory. The historical weight selection remains available as [raw observations](../weight-observations.csv), [comparison CSV](../weight-comparison.csv) and [summary JSON](../weight-summary.json) at their existing locations.
