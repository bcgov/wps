import { Alert, type AlertColor, Snackbar } from '@mui/material'
import { RunType } from '@wps/api/runType'
import React from 'react'
import type { RasterError } from '@/features/sfmsInsights/components/map/layerManager'
import { Granularity } from '@/features/sfmsInsights/granularity'

interface RasterErrorNotificationProps {
  error: RasterError | null
  onClose: () => void
  granularity?: Granularity
  rasterLabel?: string
  runType?: RunType
}

export const getAlertSeverity = (errorType: RasterError['type']): AlertColor => {
  switch (errorType) {
    case 'not_found':
      return 'warning'
    case 'forbidden':
      return 'error'
    default:
      return 'warning'
  }
}

const getNotFoundMessage = (rasterLabel: string, runType?: RunType, granularity?: Granularity): string => {
  if (runType === RunType.ACTUAL && granularity === Granularity.HOURLY) {
    // there are no hourly forecasts to suggest
    return `Actual ${rasterLabel} data is not available for this date and time.`
  }
  if (runType === RunType.ACTUAL) {
    return `Actual ${rasterLabel} data is not available for this date. Forecast data may be available.`
  }
  if (runType === RunType.FORECAST) {
    return `Forecast ${rasterLabel} data is not available for this date. It may not be generated yet.`
  }
  return `${rasterLabel} data not available for this date. It may not be generated yet.`
}

const getErrorMessage = (
  error: RasterError,
  rasterLabel: string,
  runType?: RunType,
  granularity?: Granularity
): string => {
  switch (error.type) {
    case 'not_found':
      return getNotFoundMessage(rasterLabel, runType, granularity)
    case 'forbidden':
      return `Access denied to ${rasterLabel} data. Please check your authentication.`
    case 'network':
      return `${rasterLabel} data not available. It may not exist for this date or there was a network issue.`
    default:
      return error.message || `Failed to load ${rasterLabel} data.`
  }
}

const RasterErrorNotification = ({
  error,
  onClose,
  rasterLabel = 'Raster',
  granularity,
  runType
}: RasterErrorNotificationProps) => {
  if (!error) {
    return null
  }

  const severity = getAlertSeverity(error.type)
  const message = getErrorMessage(error, rasterLabel, runType, granularity)

  return (
    <Snackbar
      anchorOrigin={{ horizontal: 'center', vertical: 'bottom' }}
      autoHideDuration={6000}
      onClose={onClose}
      open={true}
    >
      <Alert onClose={onClose} severity={severity} variant="filled">
        {message}
      </Alert>
    </Snackbar>
  )
}

export default React.memo(RasterErrorNotification)
