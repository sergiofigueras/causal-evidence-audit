PYTHON ?= python3
VENV ?= .venv
ARTIFACT_DIR ?= reproducibility
REPRODUCED_DIR ?= reproduced_results
CONTROLLED_ARTIFACT_DIR ?= $(ARTIFACT_DIR)/counterbalanced_run
CONTROLLED_REPRODUCED_DIR ?= $(REPRODUCED_DIR)/counterbalanced_run
PY := $(VENV)/bin/python

.PHONY: rescore setup paper paper-pt-br reproduce validate validate-reproduced compare reproduce-and-validate
.PHONY: reproduce-counterbalanced validate-counterbalanced compare-counterbalanced reproduce-counterbalanced-and-validate

setup:
	$(PYTHON) -c 'import sys; assert sys.version_info >= (3, 12), "Python 3.12 or newer is required"'
	$(PYTHON) -m venv --clear $(VENV)
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install --require-hashes -r requirements.txt

paper:
	tectonic main.tex

paper-pt-br:
	tectonic main_pt_br.tex

reproduce:
	HF_HUB_DISABLE_XET=1 $(PY) reproducibility/run_causal_grounding_pilot.py \
		--models qwen3-4b llama3.2-3b \
		--n-per-family 8 \
		--output-dir $(REPRODUCED_DIR)

reproduce-counterbalanced:
	HF_HUB_DISABLE_XET=1 $(PY) reproducibility/run_causal_grounding_pilot.py \
		--benchmark counterbalanced --models qwen3-4b llama3.2-3b \
		--n-per-family 8 --output-dir $(CONTROLLED_REPRODUCED_DIR)

rescore:
	$(PYTHON) reproducibility/validate_artifacts.py --artifact-dir $(ARTIFACT_DIR) \
		--write-rescore $(ARTIFACT_DIR)/rescored_pilot.json

validate:
	$(PYTHON) -m py_compile reproducibility/causal_audit_core.py
	$(PYTHON) -m py_compile reproducibility/run_causal_grounding_pilot.py
	$(PYTHON) -m py_compile reproducibility/validate_artifacts.py
	$(PYTHON) -m py_compile reproducibility/validate_manuscript.py
	$(PYTHON) -m py_compile reproducibility/validate_extended_fixture.py
	$(PYTHON) reproducibility/validate_artifacts.py --artifact-dir $(ARTIFACT_DIR) \
		--full-benchmark pilot --check-rescore $(ARTIFACT_DIR)/rescored_pilot.json
	$(PYTHON) reproducibility/validate_scoring.py
	$(PYTHON) reproducibility/shortcut_control.py
	$(PYTHON) reproducibility/validate_manuscript.py
	$(PYTHON) reproducibility/validate_extended_fixture.py
	$(PYTHON) reproducibility/validate_artifacts.py --artifact-dir $(CONTROLLED_ARTIFACT_DIR) --full-benchmark counterbalanced
	$(PYTHON) reproducibility/ordinal_sensitivity.py --run-dir $(CONTROLLED_ARTIFACT_DIR)

validate-reproduced:
	$(PYTHON) reproducibility/validate_artifacts.py --artifact-dir $(REPRODUCED_DIR)

compare:
	$(PYTHON) reproducibility/validate_artifacts.py \
		--artifact-dir $(REPRODUCED_DIR) \
		--reference-dir $(ARTIFACT_DIR)

reproduce-and-validate: reproduce
	$(MAKE) compare

validate-counterbalanced:
	$(PYTHON) reproducibility/validate_artifacts.py --artifact-dir $(CONTROLLED_REPRODUCED_DIR)

compare-counterbalanced:
	$(PYTHON) reproducibility/validate_artifacts.py \
		--artifact-dir $(CONTROLLED_REPRODUCED_DIR) --reference-dir $(CONTROLLED_ARTIFACT_DIR)

reproduce-counterbalanced-and-validate: reproduce-counterbalanced
	$(MAKE) compare-counterbalanced
