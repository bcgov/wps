[![Issues](https://img.shields.io/github/issues/bcgov/wps.svg?style=for-the-badge)](/../../issues)
[![Apache 2.0 License](https://img.shields.io/github/license/bcgov/wps.svg?style=for-the-badge)](/LICENSE)
[![Lifecycle](https://img.shields.io/badge/Lifecycle-Stable-97ca00?style=for-the-badge)](https://github.com/bcgov/repomountie/blob/master/doc/lifecycle-badges.md)
[![codecov](https://codecov.io/gh/bcgov/wps/branch/main/graph/badge.svg?token=QZh80UTLpT)](https://codecov.io/gh/bcgov/wps)

# Wildfire Predictive Services

## Description

Wildfire Predictive Services to support decision making in prevention, preparedness, response and recovery.

## Getting Started

### Dependencies

> **Note:** The VS Code dev container is **currently unsupported**. Docker Compose starts the
> API, web dev server, Postgres, redis and NATS (see below), and an optional `fake-wf1` profile
> adds a fake WF1; most data needs credentials. You can also run the project natively.

Run the backend and front end natively — see the per-component setup docs:

- Ubuntu (WSL 2 or native Linux): complete backend and frontend setup [setup/ubuntu.md](setup/ubuntu.md).
- Backend: [backend/README.md](backend/README.md) (uv, GDAL, Postgres/PostGIS, Redis; macOS dependencies via [`setup/mac.sh`](setup/mac.sh)).
- Frontend: [web/README.md](web/README.md) (Node/yarn).

### Installing

Compose is the quickest way to start the stack; native setup is better for day-to-day backend work.

#### Running the api (native — recommended)

Refer to [backend/packages/wps-api/README.md](backend/packages/wps-api/README.md) (Ubuntu setup in [setup/ubuntu.md](setup/ubuntu.md); other backend setup in [backend/README.md](backend/README.md)).

#### Running the front end (native — recommended)

Refer to [web/README.md](web/README.md)

#### Running the application locally with Compose

1. On a clean Docker host, build the API base image first with `docker compose build api-base` (Docker BuildKit builds services in parallel, so `api-base` must exist before `migrations`/`api` build). Then run `docker compose up --build` (or `podman compose up --build`). It starts without an env file, using the non-secret local defaults in `docker-compose.yml`, but most data then fails to load (see the table below). The first start builds the API base image from source (it compiles tippecanoe), then the API image, and migrates a fresh database, so give it several minutes.
2. Open [http://localhost:3000](http://localhost:3000) for the front end (Vite dev server) and [http://localhost:8080/api/docs](http://localhost:8080/api/docs) for the API.
3. Log in with your IDIR. Compose points at the dev SSO (`dev.loginproxy.gov.bc.ca`, client `wps-3981`); your IDIR needs a role on that client.
4. For data, put real credentials in a git-ignored `.env` in the repo root. Compose loads it when present, and the same file works for native runs. Service hostnames and ports inside the stack are fixed by `docker-compose.yml`.

| Needs a `.env`? | What | Variables |
| --- | --- | --- |
| No | Stack, login, API docs | none |
| No | Station list (opt-in `fake-wf1` profile, from test fixtures) | `WFWX_*` set to `fake-wf1` (see below) |
| Yes | Weather data and real stations (WF1) | `WFWX_AUTH_URL`, `WFWX_BASE_URL`, `WFWX_USER`, `WFWX_SECRET` |
| Yes | ASA, SFMS and snow (object store) | `OBJECT_STORE_SERVER`, `OBJECT_STORE_USER_ID`, `OBJECT_STORE_SECRET`, `OBJECT_STORE_BUCKET` |
| Yes | Weather Toolkit charts (weather object store) | `WX_OBJECT_STORE_SERVER`, `WX_OBJECT_STORE_USER_ID`, `WX_OBJECT_STORE_SECRET`, `WX_OBJECT_STORE_BUCKET` |

Without the WF1 variables, stations and weather fail to load, and each WF1 request logs errors
with tracebacks in the API. `fake-wf1` (`docker/fake-wf1/server.py`) is behind a Compose profile
so it does not run by default and cannot interfere with real credentials in `.env`. To use it,
enable `--profile fake-wf1` and pass all four `WFWX_*` variables inline (shell variables win over
`.env`; putting them in `.env` requires passing `--profile fake-wf1` or setting
`COMPOSE_PROFILES=fake-wf1` on every run):

```sh
WFWX_AUTH_URL=http://fake-wf1:8081/pub/oauth2/v1/oauth/token \
WFWX_BASE_URL=http://fake-wf1:8081/wfwx \
WFWX_USER=fake \
WFWX_SECRET=fake \
docker compose --profile fake-wf1 up --build
```

It serves the stations in the test fixtures, filtered by the statuses the request asks for; the
API asks for active, test and project, which gives 365 stations. Station groups, dailies and
hourlies come back empty, and MoreCast forecast submissions are accepted and discarded. So screens
load, but show no weather.

Without the object store variables, ASA, SFMS, snow and the Weather Toolkit charts fail, and the API
logs the errors.

The local database starts empty: features fed by the cronjobs show no data until those jobs have run.

The API image is the same one deployed to OpenShift (root `Dockerfile`). Changes to API code need `docker compose up --build api`.

#### Developing the application in a dev container, using vscode (currently unsupported)

- Open the project and run `Dev Containers: Reopen in Container` — VS Code picks up `.devcontainer/devcontainer.json`.
- Sometimes VSCode doesn't pick up you've changed the docker container: `Dev Containers: Rebuild Container`
- Install extensions into the container, as needed.
- You can point the API database to: `host.docker.internal`
- You can start up other services outside of vscode, e.g.: `docker compose up database` and `docker compose up redis`

### Documentation

- [Database](docs/DB.md)
- [Devops](docs/DEVOPS.md)
- [Conventions](docs/CONVENTIONS.md)
- [Wildfire Glossary](https://github.com/bcgov/wps/wiki/Glossary)

## License

[Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) License - see the [LICENSE](https://github.com/bcgov/wps/blob/main/LICENSE)

## Contributing

### PRs

Your Github PR is required to pass all our CI checks, including our test coverage threshold via CodeCov: https://docs.codecov.com/docs/about-code-coverage

### Resources

- [Issues](https://github.com/bcgov/wps/issues)
- [PEP8](https://peps.python.org/pep-0008/) and [PEP20](https://peps.python.org/pep-0020/) coding conventions, but with 110 character line breaks
- [Code of Conduct](https://github.com/bcgov/wps/blob/main/CONDUCT.md)

## Acknowledgments

[![SonarCloud](https://sonarcloud.io/images/project_badges/sonarcloud-white.svg)](https://sonarcloud.io/dashboard?id=bcgov_wps)
