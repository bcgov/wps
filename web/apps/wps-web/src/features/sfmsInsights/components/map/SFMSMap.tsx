import { Box, CircularProgress } from '@mui/material'
import { ErrorBoundary } from '@sentry/react'
import { RunType } from '@wps/api/runType'
import { BC_EXTENT, CENTER_OF_BC } from '@wps/utils/constants'
import { BASEMAP_STYLE_URL, BASEMAP_TILE_URL } from '@wps/utils/env'
import { createVectorTileLayer, getStyleJson } from '@wps/utils/vectorLayerUtils'
import {
  BASEMAP_LAYER_NAME,
  getRasterLayer,
  getSnowPMTilesLayer
} from 'features/sfmsInsights/components/map/layerDefinitions'
import MapButtons from 'features/sfmsInsights/components/map/MapButtons'
import MapSelectionPill from 'features/sfmsInsights/components/map/MapSelectionPill'
import RasterLegend from 'features/sfmsInsights/components/map/RasterLegend'
import RasterTooltip from 'features/sfmsInsights/components/map/RasterTooltip'
import { RASTER_CONFIG, type RasterType } from 'features/sfmsInsights/components/map/rasterConfig'
import { isNull } from 'lodash'
import type { DateTime } from 'luxon'
import { Map as OlMap, View } from 'ol'
import { defaults as defaultControls } from 'ol/control'
import { boundingExtent } from 'ol/extent'
import { getFireCentreLinePMTilesLayer } from '@/features/map/fireCentreLayer'
import { LayerManager, type RasterError } from '@/features/sfmsInsights/components/map/layerManager'
import RasterErrorNotification from '@/features/sfmsInsights/components/map/RasterErrorNotification'
import {
  type RasterTooltipData,
  RasterTooltipInteraction
} from '@/features/sfmsInsights/components/map/rasterTooltipInteraction'
import { Granularity } from '@/features/sfmsInsights/granularity'
import 'ol/ol.css'
import { selectToken } from 'app/rootReducer'
import { fromLonLat } from 'ol/proj'
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSelector } from 'react-redux'

const MapContext = React.createContext<OlMap | null>(null)
const bcExtent = boundingExtent(BC_EXTENT.map(coord => fromLonLat(coord)))
const BC_EXTENT_PADDING = [50, 50, 50, 50]

interface SFMSMapProps {
  snowDate: DateTime | null
  rasterDate: DateTime | null
  rasterType?: RasterType
  runType?: RunType
  showSnow?: boolean
  granularity?: Granularity
  hour?: number | null
}

const SFMSMap = ({
  snowDate,
  rasterDate,
  rasterType = 'fwi',
  runType = RunType.ACTUAL,
  showSnow = true,
  granularity = Granularity.DAILY,
  hour = null
}: SFMSMapProps) => {
  const token = useSelector(selectToken)
  const [map, setMap] = useState<OlMap | null>(null)
  const [rasterTooltipData, setRasterTooltipData] = useState<RasterTooltipData>({
    value: null,
    label: 'FWI',
    pixel: null
  })
  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [rasterError, setRasterError] = useState<RasterError | null>(null)
  // Initialized to a detached div so the type is non-nullable — React replaces it with the
  // rendered element during commit, which always happens before effects fire.
  const mapRef = useRef<HTMLDivElement>(document.createElement('div'))
  const containerRef = useRef<HTMLDivElement>(null)
  const handleLoadingChange = useCallback((isLoading: boolean, error?: RasterError) => {
    setIsLoading(isLoading)
    if (error) {
      setRasterError(error)
    } else if (!isLoading) {
      // Clear error on successful load
      setRasterError(null)
    }
  }, [])

  const handleErrorClose = () => {
    setRasterError(null)
  }

  const rasterLayerManagerRef = useRef(new LayerManager({ onLoadingChange: handleLoadingChange, trackLoading: true }))
  const snowLayerManagerRef = useRef(new LayerManager({ trackLoading: false }))
  const fireCentreLineLayer = useMemo(() => getFireCentreLinePMTilesLayer({ zIndex: 54 }), [])

  useEffect(() => {
    const mapObject = new OlMap({
      target: mapRef.current,
      layers: [fireCentreLineLayer],
      controls: defaultControls({ zoom: false }),
      view: new View({
        zoom: 5,
        center: fromLonLat(CENTER_OF_BC)
      })
    })
    mapObject.getView().fit(bcExtent, { padding: BC_EXTENT_PADDING })
    setMap(mapObject)

    // Add raster tooltip interaction
    const tooltipInteraction = new RasterTooltipInteraction({
      onTooltipChange: setRasterTooltipData
    })
    mapObject.addInteraction(tooltipInteraction)

    rasterLayerManagerRef.current.setMap(mapObject)
    snowLayerManagerRef.current.setMap(mapObject)

    const loadBaseMap = async () => {
      const style = await getStyleJson(BASEMAP_STYLE_URL)
      const basemapLayer = await createVectorTileLayer(BASEMAP_TILE_URL, style, 1, BASEMAP_LAYER_NAME)
      mapObject.addLayer(basemapLayer)
    }
    loadBaseMap()

    return () => {
      mapObject.setTarget('')
    }
  }, [fireCentreLineLayer])

  useEffect(() => {
    snowLayerManagerRef.current.updateLayer(!isNull(snowDate) && showSnow ? getSnowPMTilesLayer(snowDate, token) : null)
  }, [snowDate, showSnow, token])

  useEffect(() => {
    // Clear any existing errors when changing date/type
    setRasterError(null)

    // Only load raster layer if we have a date (and an hour for hourly granularity) or if type is fuel (date-independent).
    // FMC has no hourly raster.
    const isHourly = granularity === Granularity.HOURLY
    const hasNoHourlyRaster = isHourly && (hour === null || rasterType === 'fmc')
    if (rasterType === 'fuel' || (rasterDate && !hasNoHourlyRaster)) {
      rasterLayerManagerRef.current.updateLayer(getRasterLayer(rasterDate, rasterType, token, runType, hour))
    } else {
      rasterLayerManagerRef.current.updateLayer(null)
    }
  }, [rasterDate, rasterType, runType, granularity, hour, token])

  return (
    <ErrorBoundary>
      <MapContext.Provider value={map}>
        <Box ref={containerRef} sx={{ position: 'relative', width: '100%', height: '100%', bgcolor: 'white' }}>
          <Box
            ref={mapRef}
            data-testid={'sfms-map'}
            sx={{
              width: '100%',
              height: '100%'
            }}
          ></Box>
          <RasterTooltip
            label={rasterTooltipData.label}
            value={rasterTooltipData.value}
            pixelCoords={rasterTooltipData.pixel}
            snowCovered={rasterTooltipData.snowCovered}
            decimalPlaces={RASTER_CONFIG[rasterType].tooltipDecimalPlaces}
          />
          <MapSelectionPill rasterType={rasterType} rasterDate={rasterDate} hour={hour} runType={runType} />
          <RasterLegend rasterType={rasterType} />
          <MapButtons
            map={map}
            fullScreenSourceRef={containerRef}
            initialExtent={bcExtent}
            initialExtentPadding={BC_EXTENT_PADDING}
          />
          {isLoading && (
            <Box
              sx={{
                position: 'absolute',
                top: '50%',
                left: '50%',
                transform: 'translate(-50%, -50%)',
                zIndex: 2000,
                bgcolor: 'rgba(255, 255, 255, 0.9)',
                padding: 3,
                borderRadius: 2,
                boxShadow: 3,
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 2
              }}
            >
              <CircularProgress />
              <Box sx={{ fontSize: '14px', fontWeight: 'medium' }}>Loading {RASTER_CONFIG[rasterType].label}...</Box>
            </Box>
          )}
          <RasterErrorNotification
            error={rasterError}
            onClose={handleErrorClose}
            rasterLabel={RASTER_CONFIG[rasterType].label}
            granularity={granularity}
            runType={rasterType === 'fmc' ? undefined : runType}
          />
        </Box>
      </MapContext.Provider>
    </ErrorBoundary>
  )
}

export default SFMSMap
