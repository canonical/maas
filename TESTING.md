# Testing MAAS

This document explains how the Python test suite is wired together: the
pytest plugins that bootstrap it, the fixtures each architectural layer
relies on, and the `pytest.mark` markers that change test behavior. It
is written for contributors adding or maintaining tests, not for general
usage instructions (see `AGENTS.md` for per-subdirectory conventions and
coding rules).

All Python tests live under `src/tests/`, mirroring the package layout
of the code under test (e.g. `src/maasserver/...` is tested from
`src/tests/maasserver/...`). There is no separate `tests/` package
inside each first-party package; `pyproject.toml` sets
`testpaths = ["src/tests"]`.

Tests are run with `bin/pytest`. The historical nose- and
testtools-based runners have been removed; every test is a plain
pytest test (function or class with plain assertions), there is no
`MAASTestCase`/`MAASServerTestCase` base class to inherit from.

## Running tests

```sh
bin/pytest                               # whole suite
bin/pytest src/tests/maasserver/test_x.py
bin/pytest -k test_name
make test-py                             # same as utilities/run-py-tests-ci
make test-py-cover                       # with coverage, see PY_COV_DIR
```

`utilities/run-py-tests-ci` is the canonical CI entry point. It picks a
worker count, seeds `MAAS_RAND_SEED`/`PYTHONHASHSEED` (see
[Seeds](#seeds-reproducible-randomness) below), and runs the whole
suite in one `bin/pytest -n $MAX_PROCESSES --dist=load` invocation.
There used to be three separate legs (rack-legacy, region-legacy,
main) kept apart because of incompatible process-wide setup
(crochet reactor vs. Django's test runner). That carve-out no longer
exists: the plugins in `maastesting/pytest/` now negotiate shared
process-wide state (see [Plugins](#pytest-plugins) below), so
everything runs as one pytest session.

Coverage baselines per package live in
`utilities/coverage-baselines/*.json` and are checked by CI; see that
directory if a change intentionally moves coverage.

## Package layout

- `maastesting` — the shared testing library: `factory.py` (test data
  generators), `fixtures.py` (small `fixtures`-style context managers
  still used by production-ish test helpers), `crochet.py`
  (`setup_crochet`/`wait_for`), `twisted.py` (Twisted-specific
  assertions/fixtures), `querycounter.py` (`CountQueries`), and the
  `maastesting.pytest.*` plugin modules described below.
- `src/tests/<package>/...` — the actual tests, one tree per
  first-party package (`maasserver`, `provisioningserver`,
  `metadataserver`, `maasservicelayer`, `maasapiserver`, `maascli`,
  `apiclient`, `maascommon`, `maastemporalworker`, ...).
- `src/tests/fixtures/` — cross-cutting pytest fixtures shared by the
  Django/legacy region suite (`services_mock`, `mock_openfga`,
  `mock_start_workflows`, `maas_region_test`, ...). Pulled in
  automatically for every test under `src/tests/` via
  `pytest_plugins = ("tests.fixtures",)` in `src/tests/conftest.py`.
- `src/tests/maasapiserver/fixtures/` and
  `src/tests/maasservicelayer/fixtures.py` — fixtures specific to the
  v3 API / service layer stack (`db`, `db_connection`, `fixture`,
  `services`, `mocked_api_client`, ...), imported explicitly by the
  `conftest.py` in each subtree rather than globally, because they pull
  in async/SQLAlchemy machinery that most of the suite doesn't need.

## pytest plugins

MAAS registers several `pytest11` entry points (see `pyproject.toml`),
each responsible for one slice of global test state. They live in
`src/maastesting/pytest/` and are loaded for every `bin/pytest`
invocation, in the order pytest resolves plugins (not the order
below):

| Entry point | Module | Responsibility |
|---|---|---|
| `maas-environment` | `maastesting.pytest.environment` | Per-test `MAAS_ROOT`/`MAAS_DATA`/`MAAS_CACHE`/snap env vars, clears cached globals (`MAAS_ID`, `MAAS_UUID`, `MAAS_SHARED_SECRET`). |
| `maas-database` | `maastesting.pytest.database` | Starts a throwaway PostgreSQL cluster for the whole session, manages the `maas_test` template database and per-test database creation/cleanup. |
| `maas-django` | `maastesting.pytest.django` | Boots Django settings once per process; provides the Django ORM fixtures (`maasdb`, `factory`, `admin`, `api_client`, ...). |
| `maas-legacy` | `maastesting.pytest.legacy` | Starts the Twisted/crochet reactor once per session; provides `rack_reactor_guard` and per-test Deferred/EventualResult leak detection. |
| `maas-sqlalchemy` | `maastesting.pytest.sqlalchemy` | Adds `--sqlalchemy-debug` to print SQLAlchemy queries. |
| `maas-perftest` | `maastesting.pytest.perftest` | Performance-tracing fixtures (`perf`) used by `src/perftests`. |
| `maas-seeds` | `maastesting.pytest.seeds` | Deterministic, reproducible `random` seeding; reports the seed used on failure. |

These plugins are entry points, not local `conftest.py` files, so they
apply to the whole process regardless of which subdirectory you point
`bin/pytest` at. **If you change one of these modules, you must run
`make install` (or otherwise reinstall the editable package) for the
entry point metadata to pick up the change.** This is the most common
reason a fixture change appears to have no effect.

### Environment (`maastesting.pytest.environment`)

Autouse, function-scoped. Every test gets a private `MAAS_ROOT`,
`MAAS_DATA`, `MAAS_CACHE` and snap environment (`SNAP_COMMON`,
`SNAP_VERSION`, `SNAP_REVISION`, `SNAP_ARCH`) under `tmpdir`, with
`run-skel`/`package-files` copied in. `SNAP` itself is deliberately
left unset (see the comment in `environment.py`): setting it would
change path-prefixing behavior tests don't expect.

A second autouse fixture, `clean_globals`, resets the module-level
cached singletons in `provisioningserver.utils.env`
(`MAAS_ID`/`MAAS_UUID`/`MAAS_SHARED_SECRET`/`MAAS_SECRET`) so that one
test setting a shared secret or system ID can't leak into the next.

### Database (`maastesting.pytest.database`)

Session-scoped. On `pytest_load_initial_conftests` it spins up a
`postgresfixture` Postgres cluster and stashes it
(`cluster_stash`/`db_template_stash`), then tears it down in
`pytest_unconfigure`.

Key fixtures:

- `templatemaasdb` (session) — builds/validates the `maas_test`
  template database once, optionally reloading its initial SQL if
  `--initial-db` or the schema has changed.
- `ensuremaasdb` (function) — creates a fresh per-test, per-xdist-worker
  database cloned from the template, and drops it at teardown.

`--initial-db` and `--force-recreate-db` are `pytest_addoption` flags
for pointing at a different initial SQL/dump and forcing a template
rebuild, respectively.

This plugin underpins both the Django ORM fixtures below and the raw
SQLAlchemy `db_connection` fixture used by `maasservicelayer`/
`maasapiserver` tests — they share the same cluster and the same
template-cloning mechanism, just through different interfaces.

### Django (`maastesting.pytest.django`)

Sets `DJANGO_SETTINGS_MODULE`/`MAAS_ROOT` and calls `django.setup()`
exactly once, in `pytest_load_initial_conftests` (before collection),
because Django settings modules can only be configured once per
process. Registers the markers `allow_transactions`, `recreate_db`,
`real_post_commit_hooks` (see [Markers](#pytestmark-reference)).

Fixtures (all function-scoped unless noted):

- `ensuremaasdjangodb` — points Django's `settings.DATABASES["default"]`
  at the `ensuremaasdb`-created database for the duration of the test.
- `maasdb` — the fixture almost every Django-backed test depends on
  (directly or via `factory`). Enables DB connections, resets query
  counters, and wraps the test in `transaction.atomic()` so it rolls
  back cleanly. The exception is a test marked `allow_transactions`:
  commits are then allowed, and the whole database is dropped and
  recreated afterwards instead of rolled back, since a commit may
  have happened and rollback alone would not be enough to reset state.
- `factory` — depends on `maasdb`; returns `maasserver.testing.factory`
  (the Django-model object factory), with post-commit hooks mocked out
  unless the test carries `real_post_commit_hooks`.
- `admin`, `maas_user` — convenience wrappers around `factory` for a
  commissioned admin/user.
- `api_client`, `admin_api_client` — authenticated OAuth API test
  clients for the legacy Django API.

`src/tests/conftest.py` adds one more Django-adjacent fixture,
`transactional_maasdb`, for tests that need a *real* top-level
transaction (committing for real) instead of the default rolled-back
one — it flips `transaction.set_autocommit(True)` after rolling back
whatever `maasdb` started.

### Legacy/Twisted (`maastesting.pytest.legacy`)

Session-scoped `_crochet_reactor` fixture starts the Twisted reactor
exactly once via `maastesting.crochet.setup_crochet()`, installs
bounded thread pools, and disables default database connections on
the reactor thread. This replaces the old `MAASTwistedRunTest`/
`run_tests_with` machinery: tests that need the reactor use
`@inlineCallbacks` plus `maastesting.crochet.wait_for(timeout=...)` to
block the (synchronous) pytest test function on the Deferred, instead
of a custom test-runner class.

Two *autouse* safety nets apply to every test in the process:

- `_eventual_result_guard` — fails the test if a crochet
  `EventualResult` was created but never retrieved, or fired but never
  read; this catches orphaned `wait_for`-wrapped calls.
- `pytest_pyfunc_call` hook — fails any test marked
  `rack_reactor_guard` that returns a bare Deferred, generator, or
  coroutine instead of an assertion-producing synchronous result (i.e.
  forgetting to decorate with `wait_for`).

The opt-in `rack_reactor_guard` marker additionally runs
`_rack_reactor_guard`, which inspects the reactor's thread pools and
delayed calls after the test and fails loudly if anything (a stray
`callLater`, a busy threadpool, a leaked process) is still pending —
see [Markers](#pytestmark-reference).

### SQLAlchemy (`maastesting.pytest.sqlalchemy`)

Just adds `--sqlalchemy-debug`, which `maasapiserver`'s `test_config`
fixture reads to turn on SQL echoing for a single run.

### Seeds (reproducible randomness)

`configure_seeds` (session) reads `MAAS_RAND_SEED`/`PYTHONHASHSEED`
from the environment (falling back to a fresh random value, which
`run-py-tests-ci` always provides so CI runs are reproducible given the
logged seed), and `random_seed` (autouse, function-scoped) reseeds
Python's `random` module before every test so that `factory.make_*`
calls are deterministic for a given seed. On a test failure, the seeds
used are attached to the failure report — if you need to reproduce a
flaky/randomly-failing test locally, copy `MAAS_RAND_SEED=... PYTHONHASHSEED=...`
from the failure output and re-run with those exported.

### Perftest

Only relevant to `src/perftests` (`make test-perf`). `perf_tracer` lets
a test opt into tracers (`timing`, `queries`, `memory`, `profiling`)
recorded by `PerfTester`, which also applies `pytest.mark.recreate_db`
automatically so each perf test starts from a clean database.

## Fixture reference by layer

Test fixtures differ by architectural layer because the underlying
transaction/connection story differs (see `AGENTS.md` for the
three-tier v3 API architecture, and the legacy Django layer).

### Legacy Django region tests (`maasserver`, `metadataserver`)

Chain: `ensuremaasdb` → `ensuremaasdjangodb` → `maasdb` → `factory`.
Tests ask for whichever fixture they need directly; asking for
`factory` is enough to get a usable, isolated database.

`src/tests/fixtures/__init__.py` adds the shared region-specific
layer on top:

- `services_mock` — a `Mock(spec=ServiceCollectionV3)` with every
  service attribute separately speced, for Django-side code that
  reaches into the v3 service layer.
- `mock_openfga` — patches `maasserver.openfga._get_client` with an
  `OpenFGAClientMock`.
- `mock_start_workflows` — mocks out every Temporal `start_workflow`
  call site so tests don't accidentally kick off real workflows.
- `maas_region_test` — the common "region test" bundle: asserts no
  post-commit hooks leaked in or out, resets Django's query log, tags
  the DB connection with the test's node id (useful when reading
  `pg_stat_activity` while debugging), ensures `MAAS_DATA`/`MAAS_ROOT`
  subdirectories exist, and wraps the test with
  `legacy_maas_server_setup` (disables the `STATE_TRANSITION_EVENT_CONNECT`
  signal and applies `IntroCompletedFixture`). Most "normal" region
  tests that touch models, forms, or API views via Django should use
  this fixture rather than composing `maasdb`/`mock_openfga` by hand.

### v3 service layer / API (`maasservicelayer`, `maasapiserver`)

This stack is async (`pytest.mark.asyncio`) and talks to Postgres
through SQLAlchemy Core, not the Django ORM — see
`src/maasservicelayer/README.md` for the repository → service → API
architecture these fixtures support.

- `db` (`src/tests/maasapiserver/fixtures/db.py`) — a
  `maasservicelayer.db.Database` built from `test_config`, backed by
  `ensuremaasdb`.
- `db_connection` — a single `AsyncConnection` for the test. By
  default it begins a transaction and replaces `commit` with a
  function that raises `AssertionError`, so a test can't accidentally
  commit and leak state into the next test. Mark the test
  `allow_transactions` to get a real, committable connection instead;
  the database is then dropped and rebuilt afterwards, the same
  trade-off as the Django `maasdb` fixture.
- `fixture` (`Fixture` class) — the v3-layer analogue of `factory`:
  helper methods to insert rows via the repository layer for test
  setup.
- `services` / `services_mock` — a mocked `ServiceCollectionV3` for
  API-handler tests that want to assert on service calls without a
  real database.
- `app_with_mocked_services` / `app_with_mocked_services_user` /
  `mocked_api_client` / `mocked_api_client_user` — build a FastAPI
  `TestClient`-equivalent (`httpx.AsyncClient`) wired to a shared app
  instance with services mocked. The shared app is cached per-process
  for speed; if a test needs to mutate the app itself (add middleware,
  override a dependency), use `create_app_with_mocks(...)` to get a
  dedicated instance instead — mutating the shared one fails the test
  with an explicit message telling you to do that.
- `ReadOnlyRepositoryCommonTests`/`RepositoryCommonTests`
  (`src/tests/maasservicelayer/db/repositories/base.py`) and
  `ReadOnlyServiceCommonTests`/`ServiceCommonTests`
  (`src/tests/maasservicelayer/services/base.py`) — abstract base test
  classes providing a standard battery of CRUD/filter tests; a
  concrete repository/service test subclasses one of these and only
  implements the abstract fixtures (`repository_instance`,
  `created_instance`, etc.), rather than reimplementing the whole CRUD
  test matrix per repository.
- `ApiCommonTests` (`src/tests/maasapiserver/v3/api/public/handlers/base.py`)
  — same idea for API handlers: implement `endpoints_with_authorization`
  (and optionally `endpoints_with_authentication_only`) and the base
  class exercises authentication/authorization behavior against every
  listed endpoint.

### Twisted/rack daemon tests (`provisioningserver`)

No `maasdb`/`factory` — these tests don't talk to Postgres. The
building blocks are the crochet/Twisted primitives from
`maastesting.twisted`/`maastesting.crochet`
(`wait_for`, `extract_result`, `TwistedLoggerFixture`,
`always_succeed_with`/`always_fail_with`) plus whatever
`provisioningserver.rpc.testing` fixtures a given subsystem needs
(e.g. `MockClusterToRegionRPCFixture`/`MockLiveClusterToRegionRPCFixture`
for RPC (remote procedure call) tests, and the shared
`provisioningserver.rpc.testing.register_rpc_fixture_cleanup(request,
fixture, shutdown)` helper for wiring that fixture's teardown into
pytest's `request.addfinalizer` — use this instead of writing another
local `_cleanup_rpc_fixture` copy).

A test that returns a bare Deferred (via `@inlineCallbacks`) must:

1. Decorate with `@wait_for(timeout=TIMEOUT)` (from
   `maastesting.crochet`) so pytest gets a synchronous return value.
2. Mark the class or test `@pytest.mark.rack_reactor_guard` if it is
   the kind of test the reactor-cleanup checks are meant to catch
   (anything that schedules real reactor work — `callLater`,
   `deferToThread`, subprocess spawning). Pure in-memory Deferred
   algebra tests (e.g. exercising `pause()`/`deferWithTimeout()` against
   a fake `Clock()`) don't need the marker, since they never touch the
   real reactor the guard inspects.

## `pytest.mark` reference

| Marker | Registered in | Meaning |
|---|---|---|
| `rack_reactor_guard` | `maastesting.pytest.legacy` | Opt-in per-test Twisted reactor leak/cleanup checks (threadpools quiescent, no stray delayed calls, no un-retrieved `EventualResult`s), and a hook that fails the test if it returns an un-awaited Deferred/generator/coroutine. Apply to a whole class or an individual test; see [Twisted/rack daemon tests](#twistedrack-daemon-tests-provisioningserver). |
| `allow_transactions` | `maastesting.pytest.django`, also honored by `maasapiserver`'s `db_connection` | Allows a test to call `transaction.commit()`/commit on its connection. Without it, `maasdb`/`db_connection` make commits impossible (raising, or simply rolling back at teardown) so that tests stay isolated without needing a full DB rebuild. Use sparingly — it's slower, because the whole database is dropped and recreated afterwards instead of a rollback. |
| `recreate_db` | `maastesting.pytest.django` | Re-create the database before each test run (used by perf tests via the `perf` fixture, and available to any test that needs a guaranteed-pristine schema rather than relying on rollback). |
| `real_post_commit_hooks` | `maastesting.pytest.django` | By default the `factory` fixture mocks out Django post-commit hook execution (`maasserver.utils.orm.post_commit_hooks`/`post_commit_do`) since most tests don't want real side effects firing; mark a test with this to exercise the real hook-running behavior. |
| `asyncio` | `pytest-asyncio` (`asyncio_mode = "auto"` in `pyproject.toml`) | `asyncio_mode = "auto"` means async test functions run under asyncio *without* needing this marker explicitly on free functions, but it is still applied to classes (`ReadOnlyServiceCommonTests`, `ApiCommonTests`, etc.) so every method in them is treated as an asyncio test regardless of whether `async def` is used directly. |
| `parametrize` | pytest core | Standard pytest parametrization. Prefer this over hand-rolled `for x in values: ...` loops inside a test body — a loop silently stops at the first failure and reports one failure for the whole test, while `parametrize` reports (and can rerun) each case independently. |
| `usefixtures` | pytest core | Apply a fixture to a test/class without taking it as an argument — common for autouse-adjacent setup needed only by some classes in a file (e.g. `pytest.mark.usefixtures("maasdb", "factory")` on a whole class). |
| `skip`, `skipif` | pytest core | Standard conditional/unconditional skips. Always include a reason string. |
| `filterwarnings` | pytest core | Per-test warning filter override; used sparingly (e.g. `ApiCommonTests` suppresses a known "coroutine was never awaited" warning that only fires because a mocked service method's return value is itself accessed synchronously in the handler). |

New custom markers must be registered via `config.addinivalue_line("markers", ...)`
in the owning plugin's `pytest_configure` (see `legacy.py`/`django.py`
for examples) — an unregistered marker still works but triggers a
`PytestUnknownMarkWarning`, and `pyproject.toml` turns warnings-as-errors
on for `BytesWarning` only, not marker warnings, so this is easy to miss
locally; check CI output or `pytest --strict-markers` if in doubt.

## Writing new tests: conventions

- Use plain pytest functions and `assert`, not `unittest.TestCase`
  subclasses or `self.assertEqual(...)`. If you're porting old code,
  drop the `TestCase` base entirely rather than keeping it around for
  `assertRaises`/`assertEqual` — use `pytest.raises(...)` and bare
  `assert`.
- Get fixtures by requesting them as test arguments; avoid instance
  attributes set in a `setUp`-style method unless there's no other way
  (some ported Twisted tests still do this because the autouse
  `_pytest_test_helpers`-style bridge fixtures inject `self.mocker`/
  `self.request` for historical reasons — don't copy that pattern into
  new tests).
- Prefer `mocker` (from `pytest-mock`) over `unittest.mock.patch` as a
  context manager/decorator; it auto-undoes patches at teardown and
  composes cleanly with other fixtures.
- Don't write a bare `from unittest import mock` *and*
  `from unittest.mock import Name` in the same file — pick one. If the
  module you're testing also exports a name that collides with a
  `unittest.mock` helper (e.g. a function literally called `call`),
  import the mock helper under an alias (`from unittest.mock import call as mock_call`)
  rather than shadowing the production name, which silently breaks
  assertions that use the wrong `call`.
- Don't duplicate fixture/cleanup logic across files. If you find
  yourself copying a `_cleanup_x_fixture`/`patch_x_methods` helper into
  a third file, move it into the module it's testing's `testing`
  subpackage (e.g. `provisioningserver.rpc.testing`) or into a shared
  `conftest.py`/fixtures module instead.
- Know which database story you're in before reaching for a fixture:
  Django ORM tests want `factory`/`maasdb` (optionally
  `maas_region_test` for the common region bundle); v3/service-layer
  tests want `fixture`/`db_connection`. They run against the same
  Postgres cluster but are not interchangeable — don't mix Django ORM
  calls into a `db_connection`-based test or vice versa.
- Twisted/Deferred-returning tests must be wrapped with
  `@wait_for(timeout=...)`; see
  [Twisted/rack daemon tests](#twistedrack-daemon-tests-provisioningserver).
  Forgetting this either hangs the test or (if `rack_reactor_guard` is
  set) fails fast with a clear message telling you to add it.
- When porting or writing API-handler/repository/service tests, check
  `ApiCommonTests`/`RepositoryCommonTests`/`ServiceCommonTests` first —
  most CRUD and auth-matrix behavior is already covered there, and a
  new per-endpoint test file should only need to supply the abstract
  fixtures, not reimplement the test bodies.
