import LayersIcon from '@mui/icons-material/Layers'
import { Box, Checkbox, FormControlLabel, Typography } from '@mui/material'
import { DateTime } from 'luxon'
import type { RasterType } from '@/features/sfmsInsights/components/map/rasterConfig'
import RasterTypeDropdown from '@/features/sfmsInsights/components/RasterTypeDropdown'
import SidePanelSection from '@/features/sfmsInsights/components/SidePanelSection'
import {
  CONTROL_FONT_SIZE,
  PICKER_ALIGNMENT_MARGIN,
  SUBHEADING_SX
} from '@/features/sfmsInsights/components/sidePanelControlStyles'

interface LayerAndOverlaySectionProps {
  rasterType: RasterType
  setRasterType: (rasterType: RasterType) => void
  rasterDataAvailable?: boolean
  availableRasterTypes?: RasterType[]
  showSnow: boolean
  setShowSnow: (showSnow: boolean) => void
  snowDate: DateTime | null
}

/* Data layer and overlay controls for the side panel. */
const LayerAndOverlaySection = ({
  rasterType,
  setRasterType,
  rasterDataAvailable,
  availableRasterTypes,
  showSnow,
  setShowSnow,
  snowDate
}: LayerAndOverlaySectionProps) => {
  return (
    <SidePanelSection title="Layers & Overlays" icon={<LayersIcon />}>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        <Box sx={{ marginRight: PICKER_ALIGNMENT_MARGIN }}>
          <RasterTypeDropdown
            selectedRasterType={rasterType}
            setSelectedRasterType={setRasterType}
            rasterDataAvailable={rasterDataAvailable}
            availableRasterTypes={availableRasterTypes}
          />
        </Box>
        <Box role="group" aria-labelledby="overlays-label">
          <Typography id="overlays-label" sx={{ ...SUBHEADING_SX, mb: '4px' }}>
            Overlays
          </Typography>
          <FormControlLabel
            sx={{ margin: 0, '& .MuiFormControlLabel-label': { fontSize: CONTROL_FONT_SIZE } }}
            control={
              <Checkbox
                size="small"
                checked={showSnow}
                onChange={e => setShowSnow(e.target.checked)}
                sx={{ padding: '4px', color: 'text.primary' }}
              />
            }
            label={
              <>
                Latest snow map{' '}
                {snowDate && (
                  <Box component="span" sx={{ color: 'primary.main', fontWeight: 'bold' }}>
                    {snowDate.toLocaleString(DateTime.DATE_MED)}
                  </Box>
                )}
              </>
            }
          />
        </Box>
      </Box>
    </SidePanelSection>
  )
}

export default LayerAndOverlaySection
