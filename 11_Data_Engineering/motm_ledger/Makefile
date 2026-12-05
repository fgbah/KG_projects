# Common tasks. Run `make help`.
PY ?= python3

help:
	@echo "make demo     - build the fictional demo dataset (var/demo.sqlite) and export it to web/data"
	@echo "make update   - collect live data (needs FOOTBALL_DATA_API_KEY; ratings sources are optional), export to web/data"
	@echo "make export   - re-export web/data from the live database"
	@echo "make serve    - serve the site at http://localhost:8000"
	@echo "make test     - run Python and JavaScript tests"
	@echo "make status   - show database counts, source health and recent problems"

demo:
	$(PY) -m ingest --db var/demo.sqlite demo --fresh

update:
	$(PY) -m ingest run --trigger manual

export:
	$(PY) -m ingest export

serve:
	cd web && $(PY) -m http.server 8000

status:
	$(PY) -m ingest status

test:
	$(PY) -W ignore -m unittest discover -s tests
	node --test web/tests/*.test.js

.PHONY: help demo update export serve status test
