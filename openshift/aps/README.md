# APS Gateway Configuration

This directory contains APS gateway configuration for services exposed through the BC Government API Services Portal.

## Services

| Service    | Gateway config          | Dataset / Product                      |
| ---------- | ----------------------- | -------------------------------------- |
| ASA Go API | `asa-go-gw-config.yaml`  |                                        |
| SFMS API   | `sfms-gw-config.yaml`    | `sfms-dataset.yaml`, `sfms-product.yaml` |

## Gateway IDs

Two different gateways are in play, on two different tenants, using different credentials
(see `.github/workflows/deployment.yml`/`cleanup.yml` `env:` blocks):

| Gateway ID | Tenant                | Used for                                                                                                                                                                                                                                                                                                                                                                                                                        |
| ---------- | --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `gw-313f6` | Production APS portal | Real production releases only (`production.yml`) — both Kong gateway-config publishing (`gwa publish-gateway`) and, for SFMS, Dataset/Product API Directory publishing (`gwa apply`). Credentials: `secrets.GWA_ACCT_ID` / `secrets.GWA_ACCT_SECRET`.                                                                                                                                                                       |
| `gw-11008` | Test APS portal       | All PR/dev builds (`deployment.yml`, `cleanup.yml`) — both gateway-config publishing and Dataset/Product publishing. Requires the `host: api-gov-bc-ca.test.api.gov.bc.ca` override; the test portal is a fully separate tenant, not reachable with the production credentials above. Credentials: `secrets.GWA_TEST_ACCT_ID` / `secrets.GWA_TEST_ACCT_SECRET`. Service account needs the same permissions as `gw-313f6` above. |

---

## ASA Go API

Exposes the ASA Go API at `<public-host>/api/asa-go` via rate-limiting (no key-auth).

### Publishing

Uses `gwa publish-gateway` (raw Kong format). PR builds publish to the **test** gateway
(`gw-11008`); production publishes to the **production** gateway (`gw-313f6`) — see
"Gateway IDs" above. The `--qualifier` (`pr-<number>` for PRs, `prod` for production) further
scopes configs within whichever gateway is targeted, so multiple PRs can coexist on the test
gateway without pruning each other.

See `openshift/scripts/render_asa_go_gateway_config.sh` for render usage.

### Manual production publish

```bash
APS_NAMESPACE="<gateway-id>" \
PROJECT_NAMESPACE="<oc-namespace>" \
GW_HOST="<public-host>" \
openshift/scripts/render_asa_go_gateway_config.sh prod ./asa-go-gw-config-prod.yaml

gwa config set host api.gov.bc.ca
gwa login
gwa config set --gateway <gateway-id>
gwa publish-gateway ./asa-go-gw-config-prod.yaml --qualifier prod
```

### Cleanup (PR)

Publish the empty config under the same qualifier to prune that scope. Targets the **test**
gateway (`gw-11008`), same as the PR publish above:

```bash
gwa publish-gateway openshift/aps/empty-gw-config.yaml --qualifier <suffix>
```

---

## SFMS API

The Spatial Fire Management System API provides raster downloads and point sampling.
The dedicated `wps-sfms-api-${SUFFIX}` service is reachable through the APS gateway, which
requires an API key and applies rate limits. The service has no public OpenShift route.
Its network policy is in `openshift/templates/allow_gateway_to_wps_sfms_api.yaml`.

The authenticated gateway route exposes `/api/sfms/v1/daily/{fwi,fbp,weather}`
for raster downloads and point sampling from the modernized SFMS. Use `run_type=actual` or
`run_type=forecast`, with actual as the default. Each family provides
`/{for_date}/{parameter}`, `/{for_date}/{parameter}/value`, and `/{for_date}/values`.
The legacy `/api/sfms/daily-fwi` routes remain available for daily FWI and hourly FFMC.

Hourly actuals are available under `/api/sfms/v1/hourly/{fwi,weather}` with
`/{for_date}/{hour}/{parameter}`, `/{for_date}/{hour}/{parameter}/value`, and
`/{for_date}/{hour}/values`. Supply `for_date` and `hour` in UTC, with hours from 0 to 23.
For `/2026-10-13/20`, point responses return `datetime="2026-10-13T20:00:00Z"`.
Daily point responses use `date`.
For hourly data, only `run_type=actual` is supported and it is the default. Hourly FWI includes FFMC,
ISI, and FWI. Weather includes temperature, relative humidity, wind speed, wind
direction, and precipitation.

Daily and hourly family requests return 404 when every raster in the family is missing.
Otherwise, missing rasters or required archived inputs return null and are listed in `unavailable`.
Nodata, nonfinite samples, and coordinates outside the extent return null without an
entry in `unavailable`. Other storage or upstream data errors still fail the request.

Rasters may be overwritten by later runs and do not form atomic snapshots. Hourly
weather may arrive before FWI, which requires daily BUI.
Daily FMC is shared by date across run types. Daily grass
curing uses the latest successful run's archived input and is unavailable if none was recorded.

The Directory title is `SFMS API`. The Product name is
`SFMS API${DISPLAY_SUFFIX}`, and the dataset identifier is `psu-sfms-${SUFFIX}`.
For an existing Product, use Edit Product in the APS portal to rename it before
publishing. This preserves its appId, environments, and existing approvals.

The Kong service name defaults to `psu-sfms-${SUFFIX}` and can be overridden with
`SFMS_SERVICE_NAME`. Gateway resources use the tag
`ns.${APS_NAMESPACE}.${SFMS_GATEWAY_QUALIFIER}`. The renderer uses `sfms-${SUFFIX}`
for all environments.

### Two publishing flows, both split by PR vs. production tenant

Both flows below publish to `gw-11008` on the **test** APS portal for PR builds
(`deployment.yml`, `cleanup.yml`), and to `gw-313f6` on the **production** APS portal for real
production releases (`production.yml`) — see "Gateway IDs" above. Each tenant has its own
service account; production credentials aren't valid against the test portal, and vice versa.

**Gateway config** (`gwa publish-gateway`) — deploys the Kong service/route/plugin config. The
`--qualifier` (`sfms-<suffix>` for PRs, `sfms-prod` for production) further namespaces configs
within whichever gateway is targeted, and `GW_HOST`/`PROJECT_NAMESPACE` control which actual
OpenShift backend a route forwards to.

**Dataset + Product** (`gwa apply`) — publishes the API Directory (devportal) listing. Has no
qualifier-equivalent scoping of its own, so it relies entirely on being pointed at the correct
gateway/tenant for the build.

### Manual production publish

**Gateway config:**

```bash
APS_NAMESPACE="<gateway-id>" \
PROJECT_NAMESPACE="<oc-namespace>" \
GW_HOST="<public-host>" \
openshift/scripts/render_sfms_gateway_config.sh prod ./sfms-gw-config-prod.yaml

gwa config set host api.gov.bc.ca
gwa login
gwa config set --gateway <gateway-id>
gwa publish-gateway ./sfms-gw-config-prod.yaml --qualifier sfms-prod
```

```bash
openshift/scripts/render_sfms_aps_resources.sh prod /tmp/sfms-prod

gwa config set host api.gov.bc.ca
gwa login
gwa config set --gateway <gateway-id>
gwa apply -i /tmp/sfms-prod/sfms-dataset-prod.yaml
gwa apply -i /tmp/sfms-prod/sfms-product-prod.yaml
```

### Cleanup (PR)

Publish empty gateway config under the SFMS qualifier. This targets the **test** gateway
(`gw-11008`), same as the PR publish above:

```bash
gwa publish-gateway openshift/aps/empty-gw-config.yaml --qualifier sfms-<suffix>
```

Dataset and Product — delete from the API Directory. Also targets the **test** gateway
(`gw-11008`), since PR datasets/products are only ever published there, never to production:

```bash
gwa config set host api-gov-bc-ca.test.api.gov.bc.ca
gwa login
gwa config set --gateway <test-gateway-id>
TOKEN=$(grep 'api_key:' ~/.gwa-config.yaml | awk '{print $2}')
BASE="https://api-gov-bc-ca.test.api.gov.bc.ca/ds/api/v3/gateways/<test-gateway-id>"

# Dataset: delete by name
curl -X DELETE "${BASE}/datasets/psu-sfms-<suffix>" -H "Authorization: Bearer ${TOKEN}"

# Product: the DELETE endpoint uses appId, not the product name
PRODUCT_NAME="SFMS API (<suffix>)"
PRODUCT_APP_ID=$(curl -s "${BASE}/products" -H "Authorization: Bearer ${TOKEN}" | \
  jq -r --arg name "${PRODUCT_NAME}" '.[] | select(.name==$name) | .appId // empty')
curl -X DELETE "${BASE}/products/${PRODUCT_APP_ID}" -H "Authorization: Bearer ${TOKEN}"
```
