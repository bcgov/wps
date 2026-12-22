import { RunType } from '@wps/api/runType'
import { DateTime } from 'luxon'
import type { Options as GeoTIFFOptions } from 'ol/source/GeoTIFF'
import {
  getHourlyRasterTimeUTC,
  getRasterLayer,
  getSFMSNGRasterLayer,
  getSFMSNGRasterPath,
  getSnowPMTilesLayer
} from './layerDefinitions'
import { RASTER_CONFIG, type RasterType } from './rasterConfig'

type Listener = (...args: unknown[]) => void

const captureGeoTIFFOptions = vi.fn<(options: GeoTIFFOptions) => void>()

// Mock pmtiles completely to prevent any parsing
vi.mock('pmtiles', () => ({
  FetchSource: class MockFetchSource {
    url: string
    constructor(url: string) {
      this.url = url
    }
    getKey() {
      return this.url
    }
  },
  PMTiles: class MockPMTiles {}
}))

// Mock ol/source/GeoTIFF to prevent background network fetches that cause unhandled rejections
vi.mock('ol/source/GeoTIFF', () => ({
  default: class MockGeoTIFF {
    constructor(options: GeoTIFFOptions) {
      captureGeoTIFFOptions(options)
    }
    getState() {
      return 'ready'
    }
    getView() {
      return Promise.resolve({ center: [0, 0], zoom: 0 })
    }
    addEventListener() {}
    removeEventListener() {}
  }
}))

// Mock ol-pmtiles to prevent it from using real PMTiles
vi.mock('ol-pmtiles', () => ({
  PMTilesVectorSource: class MockPMTilesVectorSource {
    private listeners: Map<string, Set<Listener>> = new Map()

    addEventListener(type: string, listener: Listener) {
      if (!this.listeners.has(type)) {
        this.listeners.set(type, new Set())
      }
      this.listeners.get(type)!.add(listener)
    }

    removeEventListener(type: string, listener: Listener) {
      const typeListeners = this.listeners.get(type)
      if (typeListeners) {
        typeListeners.delete(listener)
      }
    }

    on(type: string, listener: Listener) {
      this.addEventListener(type, listener)
      return this
    }

    once(type: string, listener: Listener) {
      this.addEventListener(type, listener)
      return this
    }

    un(type: string, listener: Listener) {
      this.removeEventListener(type, listener)
      return this
    }

    getState() {
      return 'ready'
    }
  }
}))

describe('layerDefinitions', () => {
  it.each([RunType.ACTUAL, RunType.FORECAST])('should pair every %s FBP output with the static fuel COG', runType => {
    const date = DateTime.fromISO('2025-11-02')
    for (const rasterType of Object.keys(RASTER_CONFIG) as RasterType[]) {
      if (rasterType === 'fuel' || RASTER_CONFIG[rasterType].group !== 'fbp') continue
      getSFMSNGRasterLayer(date, rasterType, 'test-token', runType)
      const valuePath =
        rasterType === 'fmc'
          ? 'sfms_ng/static/fmc/2025/11/02/fmc_20251102_cog.tif'
          : `sfms_ng/${runType}/2025/11/02/${rasterType}_20251102_cog.tif`
      expect(captureGeoTIFFOptions).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sources: [
            { url: expect.stringContaining(valuePath), nodata: Number.NaN },
            { url: expect.stringContaining('sfms_ng/fuel/fbp2025_v2_3857_cog.tif') }
          ],
          sourceOptions: { headers: { Authorization: 'Bearer test-token' } },
          interpolate: false,
          normalize: false,
          projection: 'EPSG:3857'
        })
      )
    }
  })

  it.each(['fwi', 'temperature'] as const)('should load %s from a single source', rasterType => {
    getSFMSNGRasterLayer(DateTime.fromISO('2025-11-02'), rasterType, undefined)
    expect(captureGeoTIFFOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ sources: [{ url: expect.stringContaining(`${rasterType}_20251102_cog.tif`) }] })
    )
  })

  describe('getSnowPMTilesLayer', () => {
    it('should create snow layer with zIndex 53', () => {
      const snowDate = DateTime.fromISO('2025-11-02')
      const layer = getSnowPMTilesLayer(snowDate)

      expect(layer.getZIndex()).toBe(53)
    })

    it('should create snow layer with correct name property', () => {
      const snowDate = DateTime.fromISO('2025-11-02')
      const layer = getSnowPMTilesLayer(snowDate)

      expect(layer.getProperties().name).toBe('snowVector')
    })

    it('should create snow layer with minZoom of 4', () => {
      const snowDate = DateTime.fromISO('2025-11-02')
      const layer = getSnowPMTilesLayer(snowDate)

      expect(layer.getMinZoom()).toBe(4)
    })

    it('should generate correct PMTiles URL for snow layer', () => {
      const snowDate = DateTime.fromISO('2025-11-02')
      const layer = getSnowPMTilesLayer(snowDate)
      const source = layer.getSource()

      // Check that source exists
      expect(source).toBeDefined()
    })
  })

  describe('getSFMSNGRasterLayer', () => {
    it('should generate SFMSNG actual COG paths for FWI rasters', () => {
      const rasterDate = DateTime.fromISO('2025-11-02')

      expect(getSFMSNGRasterPath(rasterDate, 'fwi')).toBe('sfms_ng/actual/2025/11/02/fwi_20251102_cog.tif')
    })

    it('should generate SFMSNG actual COG paths for weather rasters', () => {
      const rasterDate = DateTime.fromISO('2025-11-02')

      expect(getSFMSNGRasterPath(rasterDate, 'relative_humidity')).toBe(
        'sfms_ng/actual/2025/11/02/relative_humidity_20251102_cog.tif'
      )
    })

    it('should generate SFMSNG forecast COG paths', () => {
      const rasterDate = DateTime.fromISO('2025-11-05')

      expect(getSFMSNGRasterPath(rasterDate, 'fwi', RunType.FORECAST)).toBe(
        'sfms_ng/forecast/2025/11/05/fwi_20251105_cog.tif'
      )
    })

    it.each([RunType.ACTUAL, RunType.FORECAST])('should generate %s danger rating COG paths', runType => {
      const rasterDate = DateTime.fromISO('2025-11-05')

      expect(getSFMSNGRasterPath(rasterDate, 'danger_rating', runType)).toBe(
        `sfms_ng/${runType}/2025/11/05/danger_rating_20251105_cog.tif`
      )
    })

    it('should generate run-specific SFC COG paths', () => {
      const rasterDate = DateTime.fromISO('2025-11-05')

      expect(getSFMSNGRasterPath(rasterDate, 'sfc', RunType.FORECAST)).toBe(
        'sfms_ng/forecast/2025/11/05/sfc_20251105_cog.tif'
      )
    })

    it.each(['tfc', 'cfb', 'hfi', 'fire_area_30min'] as const)(
      'should generate run-specific %s COG paths',
      rasterType => {
        const rasterDate = DateTime.fromISO('2025-11-05')

        expect(getSFMSNGRasterPath(rasterDate, rasterType, RunType.FORECAST)).toBe(
          `sfms_ng/forecast/2025/11/05/${rasterType}_20251105_cog.tif`
        )
      }
    )

    it('should generate the shared FMC COG path regardless of run type', () => {
      const rasterDate = DateTime.fromISO('2025-11-05')
      const expectedPath = 'sfms_ng/static/fmc/2025/11/05/fmc_20251105_cog.tif'

      expect(getSFMSNGRasterPath(rasterDate, 'fmc', RunType.ACTUAL)).toBe(expectedPath)
      expect(getSFMSNGRasterPath(rasterDate, 'fmc', RunType.FORECAST)).toBe(expectedPath)
    })

    it('should generate hourly COG paths keyed by the UTC hour', () => {
      const rasterDate = DateTime.fromISO('2025-07-03')

      expect(getSFMSNGRasterPath(rasterDate, 'ffmc', RunType.ACTUAL, 13)).toBe(
        'sfms_ng/actual/hourly/2025/07/03/20/ffmc_2025070320_cog.tif'
      )
    })

    it('should put late evening hours in the next UTC day', () => {
      const rasterDate = DateTime.fromISO('2025-07-03')

      expect(getSFMSNGRasterPath(rasterDate, 'temperature', RunType.FORECAST, 21)).toBe(
        'sfms_ng/forecast/hourly/2025/07/04/04/temperature_2025070404_cog.tif'
      )
    })

    it('should generate the hourly path for hour 0', () => {
      expect(getSFMSNGRasterPath(DateTime.fromISO('2025-07-03'), 'isi', RunType.ACTUAL, 0)).toBe(
        'sfms_ng/actual/hourly/2025/07/03/07/isi_2025070307_cog.tif'
      )
    })

    it('should keep the shared FMC COG path when an hour is given', () => {
      expect(getSFMSNGRasterPath(DateTime.fromISO('2025-07-03'), 'fmc', RunType.ACTUAL, 13)).toBe(
        'sfms_ng/static/fmc/2025/07/03/fmc_20250703_cog.tif'
      )
    })

    it('should load the hourly raster when an hour is given', () => {
      getSFMSNGRasterLayer(DateTime.fromISO('2025-07-03'), 'fwi', undefined, RunType.ACTUAL, 13)
      expect(captureGeoTIFFOptions).toHaveBeenLastCalledWith(
        expect.objectContaining({
          sources: [{ url: expect.stringContaining('sfms_ng/actual/hourly/2025/07/03/20/fwi_2025070320_cog.tif') }]
        })
      )
    })

    it('should create fire weather layer with zIndex 52', () => {
      const rasterDate = DateTime.fromISO('2025-11-02')
      const layer = getSFMSNGRasterLayer(rasterDate, 'fwi', 'test-token')

      expect(layer.getZIndex()).toBe(52)
    })

    it('should have lower zIndex than snow layer', () => {
      const date = DateTime.fromISO('2025-11-02')
      const snowLayer = getSnowPMTilesLayer(date)
      const fireWeatherLayer = getSFMSNGRasterLayer(date, 'fwi', 'test-token')
      const fireWeatherLayerZIdx = fireWeatherLayer.getZIndex()

      expect(snowLayer.getZIndex()).toBeGreaterThan(fireWeatherLayerZIdx!)
    })
  })

  describe('layer ordering', () => {
    it('should ensure snow layer renders on top of fire weather rasters', () => {
      const date = DateTime.fromISO('2025-11-02')
      const snowLayer = getSnowPMTilesLayer(date)
      const fwiLayer = getSFMSNGRasterLayer(date, 'fwi', 'test-token')
      const dmcLayer = getSFMSNGRasterLayer(date, 'dmc', 'test-token')
      const dcLayer = getSFMSNGRasterLayer(date, 'dc', 'test-token')

      const snowZIndex = snowLayer.getZIndex()!
      const fwiZIndex = fwiLayer.getZIndex()!
      const dmcZIndex = dmcLayer.getZIndex()!
      const dcZIndex = dcLayer.getZIndex()!

      expect(snowZIndex).toBeGreaterThan(fwiZIndex)
      expect(snowZIndex).toBeGreaterThan(dmcZIndex)
      expect(snowZIndex).toBeGreaterThan(dcZIndex)
    })
  })

  describe('getHourlyRasterTimeUTC', () => {
    it.each([
      ['2025-07-03', 13, '2025-07-03T20:00:00.000Z'], // PDT, UTC-7
      ['2026-01-15', 13, '2026-01-15T21:00:00.000Z'], // PST, UTC-8
      ['2026-12-22', 13, '2026-12-22T20:00:00.000Z'] // PCT, permanent UTC-7
    ])('should convert %s at hour %d BC time to UTC', (isoDate, hour, expected) => {
      expect(getHourlyRasterTimeUTC(DateTime.fromISO(isoDate), hour).toISO()).toBe(expected)
    })

    it('should use the date regardless of the zone it was created in', () => {
      const date = DateTime.fromISO('2025-07-03T23:30:00', { zone: 'Asia/Tokyo' })
      expect(getHourlyRasterTimeUTC(date, 13).toISO()).toBe('2025-07-03T20:00:00.000Z')
    })
  })

  describe('getRasterLayer', () => {
    it('should return fuel layer when rasterType is fuel with null date', () => {
      const layer = getRasterLayer(null, 'fuel', 'test-token')
      expect(layer).toBeDefined()
      expect(layer).not.toBeNull()
      expect(layer!.getProperties().rasterType).toBe('fuel')
    })

    it('should return fuel layer when rasterType is fuel with date', () => {
      const date = DateTime.fromISO('2025-11-02')
      const layer = getRasterLayer(date, 'fuel', 'test-token')
      expect(layer).toBeDefined()
      expect(layer).not.toBeNull()
      expect(layer!.getProperties().rasterType).toBe('fuel')
    })

    it('should return fire weather layer when date is provided', () => {
      const date = DateTime.fromISO('2025-11-02')
      const layer = getRasterLayer(date, 'fwi', 'test-token')
      expect(layer).toBeDefined()
      expect(layer).not.toBeNull()
      expect(layer!.getProperties().rasterType).toBe('fwi')
    })

    it('should return weather layer when date is provided', () => {
      const date = DateTime.fromISO('2025-11-02')
      const layer = getRasterLayer(date, 'temperature', 'test-token')
      expect(layer).toBeDefined()
      expect(layer).not.toBeNull()
      expect(layer!.getProperties().rasterType).toBe('temperature')
    })

    it('should return a forecast fire weather layer when forecast data is selected', () => {
      const date = DateTime.fromISO('2025-11-05')
      const layer = getRasterLayer(date, 'fwi', 'test-token', RunType.FORECAST)

      expect(layer).toBeDefined()
      expect(layer).not.toBeNull()
      expect(layer!.getProperties().rasterType).toBe('fwi')
    })

    it.each(['sfc', 'fmc', 'danger_rating'] as const)('should return an %s raster layer', rasterType => {
      const date = DateTime.fromISO('2025-11-05')
      const layer = getRasterLayer(date, rasterType, 'test-token', RunType.FORECAST)

      expect(layer).not.toBeNull()
      expect(layer!.getProperties().rasterType).toBe(rasterType)
    })

    it('should return null and log error when date is null for fire weather raster', () => {
      const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
      const layer = getRasterLayer(null, 'fwi', 'test-token')
      expect(layer).toBeNull()
      expect(consoleErrorSpy).toHaveBeenCalledWith('date is required for SFMS NG rasters')
      consoleErrorSpy.mockRestore()
    })

    it('should return null and log error when date is null for other fire weather types', () => {
      const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})

      expect(getRasterLayer(null, 'dmc', 'test-token')).toBeNull()
      expect(getRasterLayer(null, 'dc', 'test-token')).toBeNull()
      expect(getRasterLayer(null, 'bui', 'test-token')).toBeNull()
      expect(consoleErrorSpy).toHaveBeenCalledTimes(3)

      consoleErrorSpy.mockRestore()
    })
  })
})
