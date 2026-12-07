# P555 Native OEM Edition

**Release hold — no physical installation approved.**

The original two-clock backport is frozen at 2beb88cc73edae6e6565a1039fd5f92252e85741. The build inputs in ci/oem are verified against the successful source revision before every release-candidate build. Evidence: [extended runtime](https://github.com/XXBlackMartinXX/P555-OEM-Lab/actions/runs/47795667373) and [native coexistence/reinstall recovery](https://github.com/XXBlackMartinXX/P555-OEM-Lab/actions/runs/47829880947).

## New development tracks

- release/clock_build.py: Linux build-only qualification with caller-owned persistent keystore, exact SDK/assembler constraints, manifest version-only edit, signed payload and signer receipts. No adb, installation, key creation or upload. The test-candidate label and target SDK are deliberately retained until the native-device release scope is established. CI uses a disposable signer, never the user's production signer.
- release/resource_audit.py: inspect verified original Launcher, Settings and SystemUI resource tables; optionally compare the already exported target APKs locally. Matching names and raster/font bytes are candidates, not approved overlays. No copying proprietary assets into Git.
- release/qualification.json: bounded evidence and release-gate register. Old physical evidence is historical, not a claim of current tablet state.

The release workflow tests same-key package upgrade with existing widget bindings on native Launcher3 and audits donor resources in parallel. It does not distribute OEM APKs or signing keys.

## Local workspace

Keep source APKs, eventual release receipts, owner-controlled signing keys and output under the existing Desktop/P555 Project workspace. The Linux build helper is not a Windows deployment command. Do not install WSL, flash a kernel, clear launcher data, enable SELinux enforcing or change the current ROM merely to use this project.

The exact target APK archive was previously provided but is not available in the current session. Existing local source exports can be reused when accessible; no new tablet export is inherently required.

## Release boundaries

The current ROM has known security weaknesses. Do not use the clock tests as evidence that test-key signing, SELinux policy, old security patches, Samsung driver support or physical S Pen features have been repaired. Existing working pen service, Samsung Notes and user data must be preserved. Final installer and physical acceptance remain withheld.
