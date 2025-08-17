# Makefile for AriadneTrace project

PACKAGE_NAME = AriadneTrace
VERSION = 1.0.0
ZIP_NAME = $(PACKAGE_NAME).zip


PYTHON_PACKAGE = ariadne_trace
SCRIPTS_DIR = scripts
CONFIGS_DIR = configs
GRAFANA_DIR = grafana
SETUP_FILE = setup.py
MANIFEST_FILE = MANIFEST.in
REQ_FILE = requirements.txt

all: clean zip


clean:
	@echo "Cleaning old build files..."
	rm -rf dist build *.egg-info $(ZIP_NAME)


zip:
	@echo "Creating zip package $(ZIP_NAME)..."
	zip -r $(ZIP_NAME) $(PYTHON_PACKAGE) $(SCRIPTS_DIR) $(CONFIGS_DIR) $(GRAFANA_DIR) $(SETUP_FILE) $(MANIFEST_FILE) $(REQ_FILE)

install: zip
	@echo "Installing $(PACKAGE_NAME)..."
	pip install .


release: clean
	python setup.py sdist bdist_wheel
	twine upload dist/*

.PHONY: all clean zip install release
