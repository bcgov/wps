import { RunType } from '@wps/api/runType'
import { BC_EXTENT, PACIFIC_IANA_TIMEZONE, PDT_UTC_OFFSET } from '@wps/utils/constants'
import { API_BASE_URL } from '@wps/utils/env'
import { DateTime } from 'luxon'
import { boundingExtent } from 'ol/extent'
import VectorTileLayer from 'ol/layer/VectorTile'
import WebGLTile from 'ol/layer/WebGLTile'
import { fromLonLat } from 'ol/proj'
import GeoTIFF from 'ol/source/GeoTIFF'
import { PMTilesVectorSource } from 'ol-pmtiles'
import { FetchSource } from 'pmtiles'
import {
  pairsWithFuel,
  type RasterType,
  type SFMSNGRasterType
} from '@/features/sfmsInsights/components/map/rasterConfig'
import {
  fuelCOGColourExpression,
  getSFMSNGRasterColourExpression,
  snowStyler
} from '@/features/sfmsInsights/components/map/sfmsFeatureStylers'

export const BASEMAP_LAYER_NAME = 'basemapLayer'
export const SNOW_LAYER_NAME = 'snowVector'
export const FWI_LAYER_NAME = 'fwiRaster'
const FUEL_GRID_PATH = 'sfms_ng/fuel/fbp2025_v2_3857_cog.tif'

// BC moved to permanent Pacific Time (UTC-7) on Nov 1, 2026. A fixed offset is used from then on because browser
// timezone data can be out of date.
const BC_PERMANENT_PACIFIC_START_DATE = '2026-11-01'

/**
 * The UTC time of an hour on a date in BC Pacific time. Hourly rasters are keyed by UTC, so late evening BC hours fall
 * in the next UTC day's folder.
 */
export const getHourlyRasterTimeUTC = (date: DateTime, hour: number): DateTime => {
  const zone =
    (date.toISODate() ?? '') >= BC_PERMANENT_PACIFIC_START_DATE ? `UTC${PDT_UTC_OFFSET}` : PACIFIC_IANA_TIMEZONE
  return DateTime.fromObject({ year: date.year, month: date.month, day: date.day, hour }, { zone }).toUTC()
}

export const getSFMSNGRasterPath = (
  date: DateTime,
  rasterType: RasterType,
  runType: RunType = RunType.ACTUAL,
  hour: number | null = null
) => {
  const dateString = date.toISODate() ?? ''
  const datePath = dateString.replaceAll('-', '/')
  const dateStringBasic = dateString.replaceAll('-', '')
  if (rasterType === 'fmc') {
    // FMC rasters are stored in a unique location
    return `sfms_ng/static/fmc/${datePath}/fmc_${dateStringBasic}_cog.tif`
  }
  if (hour !== null) {
    const timeUTC = getHourlyRasterTimeUTC(date, hour)
    // Return path to hourly raster
    return `sfms_ng/${runType}/hourly/${timeUTC.toFormat('yyyy/LL/dd/HH')}/${rasterType}_${timeUTC.toFormat('yyyyLLddHH')}_cog.tif`
  }
  // Return path the daily raster
  return `sfms_ng/${runType}/${datePath}/${rasterType}_${dateStringBasic}_cog.tif`
}

export const getSnowPMTilesLayer = (snowDate: DateTime, token?: string) => {
  const isoDate = snowDate.toISODate() ?? ''
  const isoDateBasic = snowDate.toISODate({ format: 'basic' }) ?? ''
  const path = `psu/pmtiles/snow/${isoDate}/snowCoverage${isoDateBasic}.pmtiles`
  const url = `${API_BASE_URL}/object-store-proxy/${path}`

  // Create FetchSource with custom headers for authentication
  const customHeaders = new Headers()
  if (token) {
    customHeaders.set('Authorization', `Bearer ${token}`)
  }
  const fetchSource = new FetchSource(url, token ? customHeaders : undefined)

  const snowPMTilesSource = new PMTilesVectorSource({
    // @ts-expect-error - ol-pmtiles type definition issue: VectorTileSourceOptions already defines url as string,
    // creating an impossible intersection type (string & Source). Runtime works fine as PMTiles accepts Source.
    url: fetchSource
  })

  const snowPMTilesLayer = new VectorTileLayer({
    source: snowPMTilesSource,
    style: snowStyler,
    zIndex: 53,
    minZoom: 4,
    properties: { name: SNOW_LAYER_NAME }
  })
  return snowPMTilesLayer
}

export const getSFMSNGRasterLayer = (
  date: DateTime,
  rasterType: SFMSNGRasterType,
  token: string | undefined,
  runType: RunType = RunType.ACTUAL,
  hour: number | null = null,
  layerName: string = FWI_LAYER_NAME
) => {
  const path = getSFMSNGRasterPath(date, rasterType, runType, hour)
  const url = `${API_BASE_URL}/object-store-proxy/${path}`

  // Prepare headers for authentication
  const headers: Record<string, string> = {}
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  // fbp outputs pair with the static fuel COG (band 2) to label Non-fuel/Water.
  // Override nodata with NaN to retain numeric NoData sentinels; valid fuel can make combined alpha nonzero.
  const sources = pairsWithFuel(rasterType)
    ? [{ url, nodata: Number.NaN }, { url: `${API_BASE_URL}/object-store-proxy/${FUEL_GRID_PATH}` }]
    : [{ url }]

  const source = new GeoTIFF({
    sources,
    sourceOptions: {
      headers
    },
    interpolate: false,
    normalize: false,
    projection: 'EPSG:3857'
  })

  const bcExtent = boundingExtent(BC_EXTENT.map(coord => fromLonLat(coord)))

  const layer = new WebGLTile({
    source: source,
    zIndex: 52,
    opacity: 0.6,
    extent: bcExtent,
    properties: { name: layerName, rasterType },
    style: {
      color: getSFMSNGRasterColourExpression(rasterType)
    }
  })

  return layer
}

export const getFuelGridCOG = (token?: string) => {
  const url = `${API_BASE_URL}/object-store-proxy/${FUEL_GRID_PATH}`

  const headers: Record<string, string> = {}
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  return new GeoTIFF({
    sources: [
      {
        url
      }
    ],
    sourceOptions: {
      headers
    },
    interpolate: false,
    normalize: false // important, otherwise the values will be scaled to 0-1
  })
}

export const getFuelCOGTiles = (token?: string) => {
  return new WebGLTile({
    source: getFuelGridCOG(token),
    zIndex: 51,
    opacity: 0.6,
    properties: { rasterType: 'fuel' },
    style: {
      color: fuelCOGColourExpression()
    }
  })
}

/**
 * Get the appropriate raster layer based on type
 * handles both dated SFMS NG rasters and the static fuel raster. An hour (BC Pacific time) loads the hourly raster.
 */
export const getRasterLayer = (
  date: DateTime | null,
  rasterType: RasterType,
  token: string | undefined,
  runType: RunType = RunType.ACTUAL,
  hour: number | null = null
) => {
  if (rasterType === 'fuel') {
    return getFuelCOGTiles(token)
  }
  if (!date) {
    console.error('date is required for SFMS NG rasters')
    return null
  }
  return getSFMSNGRasterLayer(date, rasterType, token, runType, hour)
}
