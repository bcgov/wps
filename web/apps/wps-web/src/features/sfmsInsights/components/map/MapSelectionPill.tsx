import { Box } from '@mui/material'
import { styled } from '@mui/material/styles'
import type { RunType } from '@wps/api/runType'
import type { DateTime } from 'luxon'
import { Fragment } from 'react'
import { formatHour } from '@/features/sfmsInsights/components/HourDropdown'
import { RASTER_CONFIG, type RasterType } from '@/features/sfmsInsights/components/map/rasterConfig'
import { RUN_TYPE_LABELS } from '@/features/sfmsInsights/components/RunTypeDropdown'

// matches the date format in DateOfInterestPicker
const DATE_FORMAT = { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' } as const

const Pill = styled(Box)(({ theme }) => ({
  position: 'absolute',
  top: '13px',
  left: '50%',
  transform: 'translateX(-50%)',
  zIndex: 1000,
  display: 'flex',
  alignItems: 'center',
  gap: '10px',
  height: '24px',
  padding: '0 16px',
  borderRadius: '12px',
  backgroundColor: theme.palette.primary.main,
  boxShadow: theme.shadows[3],
  color: 'white',
  fontFamily: theme.typography.fontFamily,
  fontSize: '16px',
  fontWeight: 'bold',
  whiteSpace: 'nowrap',
  // it only describes the map, so let map drags and hovers through
  pointerEvents: 'none'
}))

const Separator = styled('span')({
  color: 'rgba(255, 255, 255, 0.5)'
})

interface MapSelectionPillProps {
  rasterType: RasterType
  rasterDate: DateTime | null
  hour: number | null
  runType: RunType
}

const MapSelectionPill = ({ rasterType, rasterDate, hour, runType }: MapSelectionPillProps) => {
  const { abbreviation, name } = RASTER_CONFIG[rasterType]
  const date = rasterDate?.toLocaleString(DATE_FORMAT)
  const time = date && hour !== null ? formatHour(hour) : undefined
  // the fuel grid is static, so it has no actual or forecast run, remove runtype from the pill
  const source = rasterType === 'fuel' ? undefined : RUN_TYPE_LABELS[runType]
  const parts = [abbreviation ?? name, date, time, source].filter(Boolean)

  return (
    <Pill data-testid="map-selection-pill">
      {parts.map((part, index) => (
        <Fragment key={part}>
          {/* the spaces keep screen readers from running the parts together; flex layout ignores them */}
          {index > 0 && (
            <>
              {' '}
              <Separator aria-hidden="true">·</Separator>{' '}
            </>
          )}
          <span>{part}</span>
        </Fragment>
      ))}
    </Pill>
  )
}

export default MapSelectionPill
