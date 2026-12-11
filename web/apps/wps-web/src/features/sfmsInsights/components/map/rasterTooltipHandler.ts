import type WebGLTileLayer from 'ol/layer/WebGLTile'
import {
  FUEL_TYPE_COLOURS,
  getAlphaBand,
  NON_FUEL_TYPES,
  pairsWithFuel,
  RASTER_CONFIG,
  type RasterType
} from './rasterConfig'
import { isNodataValue } from './sfmsFeatureStylers'

export type RasterData = Float32Array | Uint8Array | null
export type RasterTooltipValue = { value: number | string | null; label: string }

const roundToDecimalPlaces = (value: number, decimalPlaces: number): number => {
  const multiplier = 10 ** decimalPlaces
  return Math.round(value * multiplier) / multiplier
}

/**
 * Extracts raster value from layer data and determines if it should be displayed
 * This function is pure and can be tested in isolation
 */
export const getRasterTooltipData = (data: RasterData, rasterType: RasterType | undefined): RasterTooltipValue => {
  const defaultLabel = rasterType ? RASTER_CONFIG[rasterType].label : 'FWI'

  // Check if we have valid data
  if (!data || data.length === 0 || data[0] === undefined) {
    return { value: null, label: defaultLabel }
  }

  const rawValue = data[0]
  const alphaBand = getAlphaBand(rasterType)

  // openlayers appends an alpha band (always last) when GeoTIFF nodata exists; alpha 0 means
  // the pixel is transparent even when the raster band itself reads back as 0.
  if (data.length >= alphaBand && data[alphaBand - 1] === 0) {
    return { value: null, label: defaultLabel }
  }

  if (rasterType && pairsWithFuel(rasterType)) {
    const nonFuel = NON_FUEL_TYPES.find(({ value }) => value === data[1])
    if (nonFuel) {
      return { value: nonFuel.fuelCode, label: '' }
    }
  }

  // Check for NaN (can occur when undefined is coerced to number)
  if (Number.isNaN(rawValue)) {
    return { value: null, label: defaultLabel }
  }

  // Filter out nodata values
  if (isNodataValue(rawValue)) {
    return { value: null, label: defaultLabel }
  }

  // For fuel type, convert numeric value to fuel code
  if (rasterType === 'fuel') {
    const fuelType = FUEL_TYPE_COLOURS.find(f => f.value === Math.round(rawValue))
    return {
      value: fuelType ? fuelType.fuelCode : null,
      label: ''
    }
  }

  // CFB is stored as a fraction and ignition probability as a percentage
  if (rasterType === 'cfb') {
    return { value: `${Math.round(rawValue * 100)}%`, label: defaultLabel }
  }

  if (rasterType === 'ignition_probability') {
    return { value: `${Math.round(rawValue)}%`, label: defaultLabel }
  }

  const decimalPlaces = rasterType ? (RASTER_CONFIG[rasterType].tooltipDecimalPlaces ?? 0) : 0

  // Return valid data for numeric rasters
  return {
    value: roundToDecimalPlaces(rawValue, decimalPlaces),
    label: defaultLabel
  }
}

/**
 * Finds the fire weather raster layer from the map layers
 */
export const findRasterLayer = (layers: any[]): WebGLTileLayer | undefined => {
  return layers.find(l => l.getProperties()?.rasterType !== undefined) as WebGLTileLayer | undefined
}

/**
 * Extracts raster type from layer properties
 */
export const getRasterType = (layer: WebGLTileLayer): RasterType | undefined => {
  return layer.getProperties()?.rasterType as RasterType | undefined
}

/**
 * Gets raster data from layer at a specific pixel coordinate
 */
export const getRasterData = (layer: WebGLTileLayer, pixel: [number, number]): RasterData => {
  return layer.getData(pixel) as RasterData
}

/**
 * Gets tooltip data from a raster layer at a specific pixel location
 * This orchestrates the extraction of data and tooltip information
 */
export const getDataAtPixel = (layer: WebGLTileLayer, pixel: [number, number]): RasterTooltipValue => {
  const data = getRasterData(layer, pixel)
  const rasterType = getRasterType(layer)
  return getRasterTooltipData(data, rasterType)
}
