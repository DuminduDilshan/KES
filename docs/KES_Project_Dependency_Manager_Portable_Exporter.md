# KES Project Dependency Manager & Portable Exporter

## 1. Purpose

The **KES Project Dependency Manager & Portable Exporter** is a core KiCad Engineering Suite (KES) module. It analyses a KiCad project, identifies its files and external dependencies, classifies issues, collects required resources and creates a portable project folder or ZIP archive.

Supported inputs:
- `.kicad_pro` — project configuration.
- `.kicad_sch` — schematic.
- `.kicad_pcb` — PCB layout.
- Project directories and ZIP archives containing KiCad projects.

The module must not assume that a supplied file represents a complete project. It should inspect the surrounding directory, identify associated files and report missing or ambiguous project relationships.

### Main objectives

1. Discover project files and hierarchical schematic sheets.
2. Extract symbol, footprint, 3D model and documentation dependencies.
3. Resolve dependencies from project-local, global, custom and KES-managed libraries.
4. Separate resources used by the design from additional available libraries.
5. Detect, classify and help resolve project issues.
6. Collect required files into a portable directory structure.
7. Rewrite verified external paths to project-relative paths.
8. Validate the exported project and generate reports.

## 2. Import and Project Discovery

Provide drag-and-drop, file selection, folder selection and ZIP import.

When a `.kicad_pro` file is supplied, search its directory for associated schematic, PCB and support files. When a `.kicad_sch` or `.kicad_pcb` is supplied, inspect the surrounding directory for related project files. A standalone schematic or board must still be analysable, but KES should identify missing context.

If a folder or ZIP contains multiple possible projects, ask the user to select the intended project.

Create a file inventory containing:
- File name, relative path, type and size.
- Whether it is required, optional or unrelated.
- Parse status and detected integrity problems.
- Whether it belongs to the selected project.

Preserve associated hierarchical sheets and relevant project files such as project settings, design rules, worksheets, jobsets, simulation files and documentation. Do not automatically include unrelated files without showing them in the export preview.

## 3. Dependency Analysis

Build a dependency graph so every collected resource can be traced back to the project element that requires it.

### 3.1 Symbols

Extract:
- Library identifier, for example `Custom_MCU:ESP32-S3`.
- Symbol name, reference designator and value.
- Footprint and datasheet fields.
- Library nickname and source library path, if resolvable.
- Hierarchical sheet and unit information where applicable.
- Whether the symbol definition is embedded in the schematic.
- Whether its external library can be resolved.

A schematic may contain embedded symbol definitions. Do not report an embedded symbol as missing merely because its original external library file cannot be found. Report embedded status and external-library status separately.

Where possible, reconstruct standalone `.kicad_sym` libraries from embedded definitions. Preserve symbol inheritance and include required parent definitions.

### 3.2 Footprints

Extract:
- Full footprint identifier and library nickname.
- Footprint name and source `.pretty` directory.
- Source `.kicad_mod` file, if available.
- Component reference and schematic association.
- Pad count and pad numbering where available.
- Whether footprint data is embedded in the board.
- Associated 3D model references.

Collect required footprints into `.pretty` directories. Preserve pads, graphics, text, properties, attributes and model references.

Do not match footprints using similar names alone. Any replacement must be shown to the user and explicitly approved. Compare pad numbering, dimensions and relevant geometry where possible.

### 3.3 3D models

Extract model references from footprint model settings. Support `.step`, `.stp` and `.wrl`.

For each model, record:
- Original reference and resolved source path.
- Export destination.
- Referencing footprint.
- Offset, rotation and scale.
- File size and checksum.
- Used, available, missing or unverified state.

Resolve KiCad environment variables and relative paths using the actual project and KiCad configuration. Preserve all model transforms. A similarly named model is not automatically an equivalent replacement; candidate models must remain unverified until confirmed.

### 3.4 Other resources

Where relevant, identify:
- Datasheets and component documentation.
- Custom worksheets and design rule files.
- Simulation models and related files.
- Project-specific scripts and support files.
- Other resources explicitly selected by the user.

Do not package the entire KiCad installation or every installed standard library by default.

## 4. Dependency Resolution

Search for dependencies in this recommended order:

1. Project directory and subdirectories.
2. Project-specific symbol and footprint library tables.
3. Configured KiCad global libraries.
4. User-defined custom library directories.
5. KES-managed imported libraries.
6. Paths resolved through KiCad environment variables.
7. Additional directories selected by the user.

For each dependency, store its requested identifier, resolved source path, resolution method, library nickname, source type, verification status and whether it is required by the selected export mode.

Use these states:
- **Resolved** — exact dependency found and verified.
- **Embedded** — definition or data is embedded in the project.
- **Missing** — dependency could not be found.
- **Ambiguous** — multiple possible sources exist.
- **Unverified** — a candidate exists but has not been confirmed.
- **Not required** — not needed for the selected export mode.
- **Collected** — copied into the package and verified.

Never silently replace a symbol, footprint or model. Show original and proposed paths, request approval before changing project data, keep an audit trail and create backups before modifications.

## 5. Used Dependencies vs Available Libraries

The interface must distinguish between resources actually used by the design and resources that are merely available.

### Mode A — Used dependencies (default)

Include symbols used by the schematic, required inherited symbol definitions, footprints used by the PCB or selected workflow, referenced 3D models, required library tables and relevant documentation.

### Mode B — Used dependencies plus selected available libraries

Include Mode A resources plus all files from additional project-associated or user-selected libraries, including unused symbols, footprints and models.

Do not interpret this as copying every library installed with KiCad. The user must select which additional libraries to include.

Example dependency table:

| Dependency | Used | Available | Export |
|---|---:|---:|---:|
| ESP32-S3 symbol | Yes | Yes | Yes |
| Unused STM32 symbol | No | Yes | Optional |
| USB-C footprint | Yes | Yes | Yes |
| Unused connector footprint | No | Yes | Optional |
| ESP32 3D model | Yes | Yes | Yes |
| Missing sensor model | Yes | No | Resolve |

Allow filtering by type, usage, resolution status and export selection.

## 6. Issue Detection and Classification

Detect problems during project discovery, parsing, resolution, collection and validation.

### Severity levels

| Severity | Meaning | Example |
|---|---|---|
| Critical | Required resource is missing or project cannot be reliably packaged | Unresolved required footprint |
| High | Important path or library problem may prevent correct use | Broken library path or missing required table |
| Medium | Incomplete metadata or non-blocking dependency problem | Missing datasheet or ambiguous candidate |
| Low | Optional or organizational issue | Unused library file |
| Resolved | Issue corrected and verified | Missing model collected and path updated |

Severity should depend on the selected export mode. A missing 3D model may block a complete 3D package but need not block a schematic-only package.

### Issue categories

1. Project structure and file integrity.
2. Schematic and hierarchical sheets.
3. Symbols and symbol libraries.
4. Footprints and footprint libraries.
5. 3D models.
6. Library tables and nicknames.
7. External paths and environment variables.
8. Symbol-to-footprint associations.
9. Datasheets and documentation.
10. Duplicate or conflicting dependencies.
11. KiCad version compatibility.
12. PCB and schematic consistency.
13. Export portability.

### Issue record

Each issue should include:
- Unique issue ID.
- Category and severity.
- Title and detailed description.
- Affected file and component reference, if applicable.
- Original path and expected resource.
- Suggested resolution.
- Current status.
- Whether it blocks a complete export.
- User decision and resolution history.

Example:

| ID | Severity | Category | Description | Suggested action |
|---|---|---|---|---|
| KES-001 | Critical | Footprint | `Custom_MCU:ESP32-S3` cannot be resolved | Locate or import exact footprint |
| KES-002 | High | 3D model | Referenced STEP model is missing | Select the correct model |
| KES-003 | Medium | Datasheet | Datasheet field is empty for U3 | Add datasheet information |
| KES-004 | High | Library path | Custom library directory is missing | Select the correct directory |
| KES-005 | Low | Unused library | Imported footprint is not used | Exclude or include optionally |

Avoid false positives:
- Embedded symbols are not automatically missing.
- Intentionally unassigned footprints are not automatically errors.
- DNP components may have different footprint requirements.
- Missing 3D models do not necessarily prevent schematic or PCB editing.
- Unused library items are not project failures.

## 7. Issue Resolution Workflow

Provide an issue dashboard with filters for severity, category, status and export-blocking state.

Actions may include:
- Locate file.
- Search configured library directories.
- Select a replacement.
- Import a library.
- Add a library directory.
- Ignore with a recorded reason.
- Mark as intentionally unused.
- Open the affected project in KiCad.
- Re-run analysis.

Resolution sequence:

1. Search the project directory.
2. Search project-specific library tables.
3. Search configured KiCad global libraries.
4. Search KES-managed libraries.
5. Search user-selected directories.
6. Present possible candidates.
7. Validate the selected candidate.
8. Request confirmation before modifying project data.
9. Record the resolution and re-run validation.

## 8. Portable Export Package

Create a self-contained folder or ZIP. The contents depend on the selected export mode.

### Recommended directory structure

```text
ESP32_Controller_Portable/
├── ESP32_Controller.kicad_pro
├── ESP32_Controller.kicad_sch
├── ESP32_Controller.kicad_pcb
├── Libraries/
│   ├── Symbols/
│   │   ├── Custom_MCU.kicad_sym
│   │   └── Custom_Power.kicad_sym
│   ├── Footprints/
│   │   ├── Custom_MCU.pretty/
│   │   │   └── ESP32-S3.kicad_mod
│   │   └── Custom_Power.pretty/
│   └── 3D_Models/
│       ├── ESP32.step
│       └── USB_C.step
├── Datasheets/
├── Documentation/
├── Reports/
│   ├── dependency_report.html
│   ├── dependency_report.json
│   ├── issues.csv
│   └── export_manifest.json
├── sym-lib-table
├── fp-lib-table
└── README.md
```

Preserve required hierarchical sheets and relevant project-specific support files.

### Native library formats

- Symbols: `.kicad_sym`.
- Footprints: `.pretty` directories containing `.kicad_mod`.
- 3D models: `.step`, `.stp` or `.wrl`.
- Symbol library table: `sym-lib-table`.
- Footprint library table: `fp-lib-table`.

Do not rename files to a library extension unless their content is valid for that format. Preserve symbol inheritance, footprint metadata and model references.

### Portable path conversion

Example original model path:

```text
C:/Users/Engineer/Documents/KiCad/Models/ESP32.step
```

Portable reference:

```text
${KIPRJMOD}/Libraries/3D_Models/ESP32.step
```

Example symbol library table entry:

```text
(lib
  (name "Custom_MCU")
  (type "KiCad")
  (uri "${KIPRJMOD}/Libraries/Symbols/Custom_MCU.kicad_sym")
  (options "")
  (descr "Project-local custom MCU symbols")
)
```

Example footprint library table entry:

```text
(lib
  (name "Custom_MCU")
  (type "KiCad")
  (uri "${KIPRJMOD}/Libraries/Footprints/Custom_MCU.pretty")
  (options "")
  (descr "Project-local custom MCU footprints")
)
```

These are illustrative examples. Generate and validate complete tables using the syntax supported by the detected KiCad version.

Keep library nicknames stable where possible. Only rewrite a path after the dependency has been successfully resolved, copied and verified. Never rewrite a missing dependency to a non-existent destination.

### Export modes

1. **Complete Portable Project** — project files, used symbols, footprints, 3D models, library tables and relevant documentation.
2. **Project plus Selected Available Libraries** — Mode 1 plus user-selected unused libraries.
3. **Project Files Only** — project files and selected local resources; warn that external dependencies may remain.
4. **Dependency Library Package** — selected symbols, footprints, 3D models and documentation without the full project.

### Export preview

Before export, show included and excluded files, file count, estimated size, resolved and missing dependencies, unverified replacements, blocking issues, planned path changes and expected portability status.

## 9. Manifest and Reports

Generate `export_manifest.json` with project metadata, export mode, dependencies, issue counts and validation results.

Example:

```json
{
  "manifest_version": "1.0",
  "project": {
    "name": "ESP32_Controller",
    "kicad_version": "detected-version",
    "export_mode": "complete_portable_project"
  },
  "dependencies": [
    {
      "type": "symbol",
      "identifier": "Custom_MCU:ESP32-S3",
      "source_path": "original/source/path",
      "export_path": "Libraries/Symbols/Custom_MCU.kicad_sym",
      "used": true,
      "status": "collected",
      "sha256": "calculated-checksum"
    }
  ],
  "issues": {
    "critical": 0,
    "high": 0,
    "medium": 0,
    "low": 0,
    "unresolved": 0
  },
  "validation": {
    "passed": false,
    "checks": []
  }
}
```

This is a schema illustration. Production code must calculate actual paths, checksums and results.

Record, where available, original and exported paths, identifiers, referencing components, file type, file size, SHA-256 checksum, source type, used/available status and verification state.

Generate:
- HTML report for human review.
- JSON report for programmatic use.
- CSV issue list.
- README explaining how to open the exported project.

## 10. Processing Pipeline

1. **Import** — accept files, folders or ZIP archives.
2. **Discover** — identify project root and associated files.
3. **Parse** — inspect project, schematic, board and library tables.
4. **Extract** — identify symbol, footprint, model and document dependencies.
5. **Resolve** — locate dependencies in configured search locations.
6. **Scan libraries** — identify additional selected available libraries.
7. **Classify** — create issues and determine severity and export impact.
8. **Resolve issues** — allow user-approved corrections.
9. **Preview** — show exact export contents and path changes.
10. **Collect** — copy dependencies into a temporary export workspace.
11. **Rewrite paths** — update only references whose destination files are verified.
12. **Validate** — check integrity, paths, tables and KiCad compatibility.
13. **Package** — create folder and/or ZIP.
14. **Report** — generate manifest and reports.

Do not modify the original project during analysis. Work in a temporary export directory and write to the selected destination only after confirmation.

## 11. Python Module Architecture

Add this module to KES:

```text
modules/
└── project_dependency_manager/
    ├── ui/
    │   ├── import_page.py
    │   ├── analysis_page.py
    │   ├── dependency_table.py
    │   ├── issue_dashboard.py
    │   ├── resolution_dialog.py
    │   └── export_page.py
    ├── analyzers/
    │   ├── project_analyzer.py
    │   ├── schematic_analyzer.py
    │   ├── pcb_analyzer.py
    │   ├── symbol_analyzer.py
    │   ├── footprint_analyzer.py
    │   └── model_analyzer.py
    ├── resolvers/
    │   ├── library_resolver.py
    │   ├── path_resolver.py
    │   ├── symbol_resolver.py
    │   ├── footprint_resolver.py
    │   └── model_resolver.py
    ├── collectors/
    │   ├── symbol_collector.py
    │   ├── footprint_collector.py
    │   ├── model_collector.py
    │   └── documentation_collector.py
    ├── issue_engine/
    │   ├── issue_detector.py
    │   ├── issue_classifier.py
    │   └── issue_resolver.py
    ├── exporters/
    │   ├── project_exporter.py
    │   ├── library_exporter.py
    │   ├── portable_path_rewriter.py
    │   └── zip_exporter.py
    ├── validators/
    │   ├── exported_project_validator.py
    │   ├── library_validator.py
    │   └── integrity_validator.py
    └── reports/
        ├── html_report.py
        ├── json_report.py
        └── csv_report.py
```

Responsibilities:
- `project_analyzer.py`: discovers project structure and related files.
- `schematic_analyzer.py`: analyses sheets, symbol instances and embedded definitions.
- `pcb_analyzer.py`: analyses footprints and model references.
- `library_resolver.py`: locates symbol and footprint libraries.
- `path_resolver.py`: resolves KiCad variables and relative paths.
- Collectors: copy valid symbols, footprints, models and documentation.
- `issue_classifier.py`: assigns categories, severity and export impact.
- `portable_path_rewriter.py`: rewrites verified dependencies.
- Validators: check the finished package.
- Reports: generate manifest and user-facing reports.

High-level orchestration pseudocode:

```python
def process_kicad_project(input_path, export_mode):
    project = analyze_project(input_path)
    schematic = analyze_schematics(project)
    pcb = analyze_pcb(project)

    dependencies = extract_dependencies(schematic, pcb)
    resolved = resolve_dependencies(dependencies, project)
    available = scan_available_libraries(project)

    issues = classify_issues(
        project, dependencies, resolved, available, export_mode
    )

    return {
        "project": project,
        "dependencies": dependencies,
        "resolved": resolved,
        "available_libraries": available,
        "issues": issues,
        "export_mode": export_mode
    }
```

This is architectural pseudocode, not production-ready code. Functions should return structured data models and report parsing and resolution errors explicitly.

## 12. KiCad Integration Constraints

Use documented KiCad file formats and CLI features where appropriate. Detect the installed KiCad version and adapt operations to the available version.

Important constraints:
- Schematic and PCB files use structured S-expression formats. Do not modify them using broad text replacement.
- Use a format-aware parser or carefully scoped transformations that preserve file structure.
- `pcbnew` is primarily a PCB API; do not assume it provides a complete schematic API.
- Check the installed KiCad CLI version and supported commands rather than assuming all commands are available.
- Distinguish embedded symbol and footprint data from external library files.
- Generate library tables compatible with the detected KiCad version.
- Preserve symbol inheritance, footprint metadata and 3D model transforms.
- Do not assume every supplied file belongs to the same project.

KiCad provides a native project archiving function. KES should provide additional value through external dependency resolution, issue classification, portable path rewriting and isolated validation. It should not merely create another ZIP archive.

## 13. User Interface Workflow

### Page 1 — Import Project
Provide drag-and-drop, browse file/folder, ZIP import, detected project name and files, KiCad version detection and an Analyse button.

### Page 2 — Project Overview
Show project files, schematic sheet count, symbol count, footprint count, 3D model count, external dependency count, available custom libraries and parsing errors.

### Page 3 — Dependencies
Provide separate views for symbols, footprints, 3D models, documents, library tables and other files. Show identifier, source, usage, resolution state and export selection.

### Page 4 — Issues
Show severity counts and a sortable issue table. Selecting an issue should show the affected dependency, source path, explanation and resolution actions.

### Page 5 — Export Configuration
Allow export mode, destination, ZIP option, additional libraries and report options to be selected.

### Page 6 — Export Validation
Show collected files, resolved dependencies, missing and unverified dependencies, path checks, library-table checks, KiCad CLI results and final portability status.

Use explicit statuses such as **Portable**, **Portable with warnings**, **Partial export** and **Export blocked**. Creating a ZIP file alone is not proof of portability.

## 14. Validation Strategy

### Pre-export checks
- Selected project files are readable.
- Required dependencies are resolved.
- Export destinations do not collide.
- Required files can be copied.
- Planned path rewrites point to files that will exist.
- Library nicknames are unique and consistent.

### Post-export checks
- Every manifest file exists.
- File sizes and SHA-256 checksums match.
- Project-relative paths resolve inside the exported directory.
- Library tables point to existing locations.
- Referenced 3D models exist.
- Unintended references to original absolute paths are absent.
- Project files parse with the supported KiCad version.
- Supported KiCad CLI validation commands pass.

### Isolated portability test

1. Export the project on the development computer.
2. Copy the ZIP to another computer or clean virtual machine.
3. Extract it to a new directory.
4. Use a clean KiCad installation without the original custom libraries.
5. Open the schematic and PCB.
6. Verify symbols, footprints and 3D models.
7. Record remaining missing resources.

Only report **Fully portable** when required checks pass. If a check cannot be performed, mark it **Not Tested**, not Passed.

## 15. Development Roadmap

| Version | Deliverable | Acceptance target |
|---|---|---|
| v0.1 | Project import and discovery | Detect project files and associated sheets |
| v0.2 | Dependency extraction | Extract symbol, footprint and 3D references |
| v0.3 | Dependency resolution | Resolve local and configured external libraries |
| v0.4 | Issue engine | Classify missing, ambiguous and invalid dependencies |
| v0.5 | Dependency collection | Collect symbols, footprints and 3D models |
| v0.6 | Portable path rewriting | Safely generate project-relative references |
| v0.7 | Portable exporter | Produce folder and ZIP packages |
| v0.8 | Validation and reports | Verify package and generate reports |
| v1.0 | Stable release | Pass clean-computer portability test |

### First implementation milestone

Start with a read-only analyser that:
1. Accepts a KiCad project file or folder.
2. Identifies associated project files.
3. Extracts a basic inventory of schematic symbols and PCB footprints.
4. Extracts referenced 3D model paths.
5. Shows found and missing dependencies.
6. Generates a dependency report.

Do not implement automatic replacement or project modification until extraction and resolution are reliable.

## 16. Test Project Matrix

Test with projects containing:
1. Standard KiCad libraries only.
2. Custom symbols.
3. Custom footprints.
4. External absolute 3D model paths.
5. Missing footprint libraries.
6. Missing 3D models.
7. Embedded symbols.
8. Embedded PCB footprint data.
9. Hierarchical schematic sheets.
10. Duplicate library nicknames.
11. Used and unused imported libraries.
12. Broken environment-variable paths.
13. Multiple possible replacement footprints.
14. Missing datasheets.
15. Files created by different KiCad versions.

For every test, record expected dependencies, issues, export contents and validation results.

## 17. Acceptance Criteria

- [ ] Import projects from files, folders and ZIP archives.
- [ ] Identify associated project, schematic, PCB and hierarchical sheet files.
- [ ] Extract symbol dependencies and identify embedded definitions.
- [ ] Extract footprint dependencies and identify embedded board data.
- [ ] Extract 3D references and preserve transforms.
- [ ] Resolve project-local and configured external library paths.
- [ ] Separate used dependencies from available unused libraries.
- [ ] Detect missing, ambiguous and invalid dependencies.
- [ ] Classify issues by category and severity.
- [ ] Allow user-approved dependency resolution.
- [ ] Collect symbols into valid `.kicad_sym` libraries.
- [ ] Collect footprints into valid `.pretty` libraries.
- [ ] Collect 3D models without changing their geometry.
- [ ] Generate project-local library tables.
- [ ] Rewrite only verified paths.
- [ ] Preserve original project files.
- [ ] Export a folder and ZIP archive.
- [ ] Generate JSON, HTML and CSV reports.
- [ ] Validate checksums and project-relative paths.
- [ ] Identify validation steps that were not performed.
- [ ] Pass a clean-computer portability test.

## 18. Engineering Rules and Risks

### Rules

1. Never modify the original project during analysis.
2. Never silently replace a symbol, footprint or 3D model.
3. Never claim a dependency is resolved without identifying its source.
4. Never rewrite a path before verifying the collected destination file.
5. Never mark an untested validation step as passed.
6. Preserve library nicknames and design data wherever possible.
7. Record all user-approved changes.
8. Use checksums to verify copied files.
9. Make exports repeatable and deterministic.
10. Allow partial exports, but label their limitations clearly.

### Risks and mitigations

| Risk | Mitigation |
|---|---|
| KiCad file-format changes | Detect version and use version-aware parsers |
| Incorrect symbol reconstruction | Preserve embedded definitions and inheritance; validate |
| Incorrect footprint substitution | Require exact matching or explicit approval |
| Broken 3D transforms | Preserve offset, rotation and scale |
| Duplicate nicknames | Detect conflicts and require resolution |
| External absolute paths | Collect verified files and rewrite to `${KIPRJMOD}` |
| Incomplete project discovery | Show detected files and allow manual additions |
| False issue reports | Account for embedded data, DNP and intentionally unassigned footprints |
| False portability status | Validate in an isolated KiCad environment |

## 19. Recommended Implementation Order

1. Define structured data models for projects, files, dependencies and issues.
2. Implement project-file discovery.
3. Implement schematic and PCB parsing.
4. Implement symbol, footprint and 3D reference extraction.
5. Implement path and library resolution.
6. Implement issue classification.
7. Implement dependency collection.
8. Implement portable library-table generation and path rewriting.
9. Implement export packaging.
10. Implement integrity and KiCad validation.
11. Build the PySide6 UI around the tested engine.
12. Add integration and clean-computer portability tests.

Develop the analysis engine independently from the UI so each component can be tested in isolation.

## 20. Reference Documentation

Use official KiCad documentation as the primary source of truth. Check the documentation matching the installed KiCad version before relying on a command or file-format behaviour.

- [KiCad 10 Documentation](https://docs.kicad.org/10.0/en/kicad/kicad.html)
- [KiCad Command-Line Interface](https://docs.kicad.org/10.0/en/cli/cli.html)
- [KiCad Symbol Library File Format](https://dev-docs.kicad.org/en/file-formats/sexpr-symbol-lib/)
- [KiCad Footprint File Format](https://dev-docs.kicad.org/en/file-formats/sexpr-footprint/)

## Final Product Recommendation

Make this a core KES feature named **KES Project Dependency Manager & Portable Exporter**. Its advantage over ordinary project archiving is that it understands the relationships between schematic symbols, PCB footprints, 3D models and external libraries. It should produce a self-contained, traceable package and explain every unresolved dependency.

> Never claim that an export is fully portable while a required dependency remains unresolved or an essential portability check has not been completed.

When full portability cannot be verified, KES may still create a partial package, but it must clearly report the limitations.
