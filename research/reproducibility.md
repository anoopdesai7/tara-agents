# Reproduce published results without credentials

Use Python 3.11 or 3.12 from the checkout root. The article and counts require only the standard library. The build rewrites generated table regions and produces a static Pages directory. It reads no participant code.

~~~sh
python3 analysis/build.py
git diff --exit-code -- research results
python3 -m http.server 4173 --directory _site
~~~

Open /capstone.html on the local server. In a separate virtual environment install the validation tools and run checks.

~~~sh
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
python3 tests/links.py
python3 -m playwright install chromium
python3 tests/layout.py
~~~

For authorized replication from original analysis exports, place each CSV under the [input key](evidence-register.md) in a private directory, for example private/full/duels.csv. Use the original unmodified exports and an empty output directory.

~~~sh
python3 analysis/extract.py private private/rebuilt
diff -ru -x summary.json results private/rebuilt
~~~

The CSV reductions retain the measurements needed to regenerate headline aggregates. Raw text, lexical reclassification, qualitative judgment and independent fault verification require private inputs. Exact digest checks can also differ after newline conversion.

## Archived source

~~~sh
python3 experiments/prepare.py study-1
python3 experiments/prepare.py study-1 --development
python3 experiments/prepare.py study-2
~~~

Each command assembles a fresh temporary Python package, checks the recorded fingerprints and prints its parent directory. It imports no experiment modules. v11 held-out uses raw file hashes. Earlier manifests hash JSON-serialized file text. The parallel source matches all 28 listed files, development and smoke match 26, and both Study 2A manifests match all five recorded files. Files outside these manifests have weaker provenance. v08 came from executed Colab notebooks and saved configuration, without a comparable full module fingerprint.

Historical guides inside source folders predate results and mention old notebook names, paths and modes. Use the branch-specific guides below. Bundled notebook archives have been replaced by the shared source assembler. Repeated v08 cells are stored once. Outputs, credentials, machine identifiers, Drive mounts, one-off interruption edits, budget overrides and export-specific shortcuts were removed or parameterized. No automatic lock clearance or historical journal mutation is provided.

## Historical execution boundary

Read [preliminary](../experiments/preliminary/README.md), [Study 2A](../experiments/study-2/README.md) or [Study 1](../experiments/study-1/README.md) first. In a new Colab CPU runtime place a trusted checkout at the location indicated in the first cell. Run all defaults to a read-only preview of selected published counts from results/summary.json. The research inputs and credentials are absent. No live path was tested for publication.

Live use requires changing ENABLE_RUN and explicitly setting TARA_LIVE_SANDBOX to the acknowledgment string in the first cell. Configure a new run ID, a deliberate positive TARA_BUDGET_USD where applicable, and the listed Colab secrets. The fixed replay has its own scheduled calls. Historical caps are metadata. Modal costs are separate. Set a private persistent output location before paid use. The sanitized local runtime folder is ephemeral. Never upload a populated notebook or checkpoint folder.

Use only the isolated, network-blocked Modal candidate boundary with no secrets or mounted drives and with resource/time limits. Never run an author submission locally. Stop on preflight failure, missing image pin, changed source, uncertain billing or active lock. Reconcile pending request reservations and preserve manifests, pins and journals before resuming the same unchanged design. Use a new directory for changed settings. Availability of historical model routes and images is unverified.

CI compiles syntax, validates notebook structure, reconstructs source trees, tests offline numbers and checks the static website. It never runs notebook cells, legacy harness tests, inference or participant programs.
