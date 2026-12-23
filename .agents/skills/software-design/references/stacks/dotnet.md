# .NET stack adapter

`scripts/stacks/dotnet.sh` implements contract §6 for C# repos. Only `dotnet` (SDK 8+) is required, as
`preflight.sh` checks. Everything else is optional: when absent, the adapter prints one stderr line and
returns 1, and the gate turns that into a skip notice (or exit 1 under `--harness git|none`). It never
prints a stack trace. Config already in the repo wins: templates in `assets/templates/dotnet/` are
installed only when the target file is absent, and `install.sh` prints a `merge:` snippet otherwise.

| Layer | Tool | Scope behaviour |
| --- | --- | --- |
| Format (fix) | `dotnet format` | `file`/`closure`: `--include <changed .cs files>` per owning project; `full`: every target |
| Types + lint | `dotnet build --no-incremental` diagnostics | `file`: file's project, diagnostics for that file only; `closure`: affected projects; `full`: solution or every project |
| Architecture | NetArchTest test project | `dotnet test --filter Category=Architecture` when any C# or project file changed |
| Naming | IDE1006 | reported by the build diagnostics |
| Dead code | IDE0051 / IDE0052 | reported by the build diagnostics |
| Affected tests | `dotnet test --filter "Category!=Architecture"` | `closure`: test projects that reference a changed project; `full`: all |

## Format and lint

`sd_dotnet_fix` runs `dotnet format` (whitespace, style and analyzers, severity `warn`) and never fails
the run because code is unfixable: a nonzero exit is left to the check step. Only exit 126/127 returns 1.
`--include` takes repo-relative paths. A format run costs about 4-6 s, so it belongs to `fix`, not to
`sd_dotnet_check_file`, which is a single-project build (about 1.2 s in the fixture).

Naming: the template `.editorconfig` declares `dotnet_naming_rule`/`symbols`/`style` entries at severity
`warning`: types, methods, properties and public members PascalCase; interfaces `I`-prefixed PascalCase;
private fields `_camelCase`; parameters and locals camelCase. The naming rules alone do not make the build
report; the line `dotnet_diagnostic.IDE1006.severity = warning` does, because `EnforceCodeStyleInBuild` is
on. A violation arrives as `path:line IDE1006 Naming rule violation: ...`. Code that predates the rules is
baselined like any other build diagnostic (fingerprint `msbuild|IDE1006|path|message`, shared baseline,
`references/contract.md` section 7), so only new violations fail the gate.

Build output lines `path(line,col): warning CODE: message [project]` become `path:line CODE message`.
Warnings from NuGet restore (`NU*`) and MSBuild (`MSB*`) are dropped so results do not depend on restore
history; an `error MSB*`/`NU*` is an infrastructure failure (return 1, reason on stderr). `--no-incremental`
is required: MSBuild skips CoreCompile when inputs are unchanged, so analyzer warnings would vanish on
the second run. `closure` keeps warnings only for changed files and every error in the affected projects.

## Types

`Directory.Build.props` sets `<Nullable>enable</Nullable>`, `<ImplicitUsings>` and
`<EnforceCodeStyleInBuild>true</EnforceCodeStyleInBuild>` for every project below it. Nullable flow
warnings (CS86xx) are violations the gate reports; they are not silenced per file.
`TreatWarningsAsErrors` is opt-in per project with `<SdStrict>true</SdStrict>`, so brownfield projects
keep building and the baseline ratchet (below) carries the existing warnings. Severities live in
`.editorconfig` (`dotnet_diagnostic.<ID>.severity`).

## Architecture fitness

Template: `tests/Architecture.Tests/` (xUnit + `NetArchTest.Rules`). The csproj references every
project under `src/**` and passes the names to the test as assembly metadata, because the compiler drops
a project reference that no code uses. `LayeringTests` enforces the contract's 4-layer rule
(`references/contract.md` section 10) with one shared classifier. The root is the longest common
dot-prefix of the production namespaces that contain a layer segment, cut before the first layer-naming
segment: `App` for `App.Domain` and `App.Domain.Interfaces`, empty for unprefixed `Domain` and `Application`
(then segment 0 is the layer). A type's layer is the first namespace segment after the root that
names a layer (`Domain`; `Application`; `Infrastructure`;
`Presentation`, `Web`, `Api` or `Interfaces` for interfaces). So `App.Domain.Interfaces.IRepo` is domain
and `App.Application.Interfaces.IClock` is application. Two rules use it:

| Rule id | Test | Meaning |
| --- | --- | --- |
| `domain-no-outer-layer` | `Domain_does_not_depend_on_outer_layers` | domain types depend on no application, infrastructure or interfaces type |
| `application-no-adapter` | `Application_does_not_depend_on_adapters` | application types depend on no infrastructure or interfaces type |

There is deliberately no rule between infrastructure and interfaces: an Api project's `Program` composes
Infrastructure (registers its services), so Api may reference Infrastructure.
Tag every architecture test `[Trait("Category", "Architecture")]`. A failure message carries one
machine line, `ARCH|<rule>|<TypeA>;<TypeB>`, which the adapter maps to the declaring file:
`src/App.Application/Bad.cs:3 arch.application-no-adapter App.Application.Bad depends on a layer it must not ...`.
Add rules by calling `AssertNoDependency(rule, from, forbidden)` from a new `[Fact]`; keep the `ARCH|`
message shape. ArchUnitNET also works if the project references it; detection is
`NetArchTest|ArchUnitNET` in a csproj, but only the NetArchTest template ships.

## Dead code

IDE0051 (unused private member) and IDE0052 (unread private member) are set to `warning` in the
`.editorconfig` fragment and reported by the build because `EnforceCodeStyleInBuild` is on. The format
step removes IDE0051 members automatically when it runs first. IDE0005 (unused using) is not enabled:
it needs `GenerateDocumentationFile` to report in build, which adds CS1591 noise.

## Mutation

Optional and off by default. The gate calls `sd_dotnet_mutation` only under `--scope full` with
`SD_MUTATION=1`. It runs `dotnet-stryker` (or `dotnet stryker` from a tool manifest) with
`--since:<HEAD sha> --break-at 0 --reporter cleartext -O <tmpdir>` from each test project, so only code
changed since HEAD is mutated, and nothing is written into the repo. A score below `SD_MUTATION_MIN`
(default 60) yields `path:1 mutation.score <test-project> mutation score N% is below M%`. Tool missing,
no git HEAD, or Stryker failing without a score returns 1. Install: `dotnet tool install -g dotnet-stryker`.

## Property / stateful

Deferred. FsCheck or CsCheck properties run as ordinary `dotnet test` tests and are covered by the
affected-tests step. No dedicated tool is wired and none is verified here.

## Contracts

Deferred. Consumer-driven contract tests (for example Pact) are plain test projects and run with the
affected-tests step. No dedicated tool is wired and none is verified here.

## Formal

Not applicable to the adapter. State-machine checks are authored per project as ordinary tests.

## Runtime

Not gated by the adapter. Runtime fail-closed and tenant-scoping rules are code review items
(`references/review-checklist.md`), enforced by tests the project writes.

## Cross-cutting checks

`diff-guard.sh` (removed assertions) and `ratchet.sh` run from the gate and need nothing from this
adapter. `sd_dotnet_fingerprints` feeds the baseline and ratchet: build diagnostics become
`msbuild|CODE|path|message` (line and column dropped, whitespace collapsed) and architecture failures
become `netarchtest|arch.<rule>|path|message`, so baselines live in `design/baseline/dotnet-msbuild.txt`
and `dotnet-netarchtest.txt`. Failing unit tests are not fingerprinted. Codemods: Roslyn code fixes
through `dotnet format style|analyzers --diagnostics <ID>`.

Fragments: `.github/workflows/software-design-dotnet.yml` (full gate on pull requests) and
`lefthook-dotnet.yml` (staged-file `dotnet format --verify-no-changes`, to merge by hand). Install renders the gate path into the CI fragment.

## Verified

Context7 was over quota on 2026-12-16, so docs came from the vendor sites above and from running the
tools. `--since:HEAD` is rejected by Stryker 4.x ("No branch or tag or commit found"); the adapter passes
the commit sha. dotnet-stryker 5.2.0 failed to install under SDK 9.0.100, so 4.16.0 is the verified version.

| Tool | Version or doc page | Flags | Checked |
| --- | --- | --- | --- |
| dotnet format | https://learn.microsoft.com/en-us/dotnet/core/tools/dotnet-format (SDK 9.0.100) | `--include`, `--verify-no-changes`, `--no-restore`, `--severity`, `--diagnostics`; subcommands `style`, `analyzers`, `whitespace` | 2026-12-16 |
| dotnet build | SDK 9.0.100, `dotnet build --help` | `--no-incremental`, `--no-restore`, `-v q`, `-nologo` | 2026-12-16 |
| dotnet test | SDK 9.0.100, `dotnet test --help` | `--filter "Category=Architecture"`, `--filter "Category!=Architecture"`, `-nologo` | 2026-12-16 |
| NetArchTest.Rules | 1.3.2 (nuget.org; https://github.com/BenMorris/NetArchTest README) | `Types.InAssemblies`, `ResideInNamespaceMatching`, `ShouldNot().HaveDependencyOnAny`, `GetResult().FailingTypeNames` | 2026-12-16 |
| IDE0051 / IDE0052 | https://learn.microsoft.com/dotnet/fundamentals/code-analysis/style-rules/ide0051 and ide0052 | `dotnet_diagnostic.<ID>.severity = warning` | 2026-12-16 |
| xunit / Microsoft.NET.Test.Sdk / xunit.runner.visualstudio | 2.9.3 / 17.11.1 / 2.8.2 (nuget.org, restored and run) | `[Trait("Category", ...)]` | 2026-12-16 |
| Stryker.NET | dotnet-stryker 4.16.0 (https://stryker-mutator.io/docs/stryker-net/configuration/; flags run against the installed tool) | `--since:<committish>`, `--break-at`, `--reporter cleartext`, `-O`, `--skip-version-check` | 2026-12-16 |
| IDE1006 naming rules | https://learn.microsoft.com/dotnet/fundamentals/code-analysis/style-rules/ide1006 (SDK 10.0.400, run) | `dotnet_naming_rule/symbols/style`, `dotnet_diagnostic.IDE1006.severity = warning`; the naming rules without the diagnostic line did not report in build | 2026-12-17 |
| NetArchTest layer classifier | NetArchTest.Rules 1.3.2, SDK 10.0.400 (net8.0 targets, run) | `ResideInNamespaceMatching` with an anchored namespace alternation, `HaveDependencyOnAny`; rules `domain-no-outer-layer`, `application-no-adapter` | 2026-12-17 |
