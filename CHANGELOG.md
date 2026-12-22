# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- The configuration compiler (`lib.compiler`) and the graph CLI (`ariadne graph`,
  `check`, `explain`, `spec`, `spec batch`), split out of nixctl with their history.
- A watchable graph cache at `$XDG_CACHE_HOME/ariadne/graph.json`.
