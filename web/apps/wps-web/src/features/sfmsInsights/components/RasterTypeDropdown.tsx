import { Box, MenuItem, Select, type SelectChangeEvent, Typography } from '@mui/material'
import { CONTROL_FONT_SIZE, SUBHEADING_SX } from '@/features/sfmsInsights/components/sidePanelControlStyles'
import { RASTER_CONFIG, type RasterType } from './map/rasterConfig'

const SELECT_SX = {
  height: 36,
  width: '100%',
  '& .MuiSelect-select': { fontSize: CONTROL_FONT_SIZE },
  '& .MuiOutlinedInput-notchedOutline, &:hover .MuiOutlinedInput-notchedOutline': {
    borderColor: 'primary.main'
  }
}

interface RasterTypeDropdownProps {
  selectedRasterType: RasterType
  setSelectedRasterType: (rasterType: RasterType) => void
  rasterDataAvailable?: boolean
}

const RasterTypeDropdown = ({
  selectedRasterType,
  setSelectedRasterType,
  rasterDataAvailable = true
}: RasterTypeDropdownProps) => {
  const handleChange = (event: SelectChangeEvent<RasterType>) => {
    const newValue = event.target.value as RasterType
    // Prevent selecting fire weather types when data is unavailable
    if (!rasterDataAvailable && newValue !== 'fuel') {
      return
    }
    setSelectedRasterType(newValue)
  }

  return (
    <Box>
      <Typography id="raster-type-label" sx={{ ...SUBHEADING_SX, mb: '6px' }}>
        Data layer
      </Typography>
      <Select
        labelId="raster-type-label"
        id="raster-type-select"
        value={selectedRasterType}
        onChange={handleChange}
        size="small"
        sx={SELECT_SX}
      >
        {(Object.keys(RASTER_CONFIG) as RasterType[]).map(type => (
          <MenuItem
            key={type}
            value={type}
            disabled={!rasterDataAvailable && type !== 'fuel'}
            sx={{ fontSize: CONTROL_FONT_SIZE }}
          >
            {RASTER_CONFIG[type].label}
          </MenuItem>
        ))}
      </Select>
    </Box>
  )
}

export default RasterTypeDropdown
