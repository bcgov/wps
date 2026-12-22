import { Box, ListSubheader, MenuItem, Select, type SelectChangeEvent, Typography } from '@mui/material'
import type { ReactNode } from 'react'
import { CONTROL_FONT_SIZE, SUBHEADING_SX } from '@/features/sfmsInsights/components/sidePanelControlStyles'
import { RASTER_CONFIG, RASTER_GROUP_LABELS, type RasterGroup, type RasterType } from './map/rasterConfig'

const RASTER_TYPES = Object.keys(RASTER_CONFIG) as RasterType[]
const RASTER_GROUPS = Object.keys(RASTER_GROUP_LABELS) as RasterGroup[]

// groups without any of the given raster types are left out, so the menu has no empty headings
const getMenuGroups = (availableRasterTypes: RasterType[]) =>
  RASTER_GROUPS.map(group => ({
    label: RASTER_GROUP_LABELS[group],
    rasterTypes: RASTER_TYPES.filter(
      rasterType => RASTER_CONFIG[rasterType].group === group && availableRasterTypes.includes(rasterType)
    )
  })).filter(({ rasterTypes }) => rasterTypes.length > 0)

const SELECT_SX = {
  height: 36,
  width: '100%',
  '& .MuiSelect-select': { fontSize: CONTROL_FONT_SIZE },
  '& .MuiOutlinedInput-notchedOutline, &:hover .MuiOutlinedInput-notchedOutline': {
    borderColor: 'primary.main'
  }
}

const GROUP_HEADER_SX = {
  fontSize: '12px',
  fontWeight: 'bold',
  lineHeight: '18px',
  color: 'text.primary',
  backgroundColor: '#f7f6f4',
  paddingX: '16px'
}

// Select gives every child option props, including role="option", so only the heading's text is passed on
const GroupHeader = ({ children }: { children: ReactNode }) => (
  <ListSubheader sx={GROUP_HEADER_SX}>{children}</ListSubheader>
)

const LayerLabel = ({ rasterType }: { rasterType: RasterType }) => {
  const { abbreviation, name } = RASTER_CONFIG[rasterType]
  return (
    <>
      {abbreviation && (
        <>
          <Box component="span" sx={{ color: 'primary.main', fontWeight: 'bold', marginRight: '4px' }}>
            {abbreviation}
          </Box>{' '}
        </>
      )}
      {name}
    </>
  )
}

const MENU_ITEM_SX = { fontSize: CONTROL_FONT_SIZE, paddingLeft: '24px' }

interface RasterTypeDropdownProps {
  selectedRasterType: RasterType
  setSelectedRasterType: (rasterType: RasterType) => void
  rasterDataAvailable?: boolean
  availableRasterTypes?: RasterType[]
}

const RasterTypeDropdown = ({
  selectedRasterType,
  setSelectedRasterType,
  rasterDataAvailable = true,
  availableRasterTypes = RASTER_TYPES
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
        // the closed dropdown also names the group, as the menu's headings aren't visible
        renderValue={rasterType => (
          <>
            {RASTER_GROUP_LABELS[RASTER_CONFIG[rasterType].group]} · <LayerLabel rasterType={rasterType} />
          </>
        )}
        size="small"
        sx={SELECT_SX}
      >
        {/* Select needs its menu items as direct children, so the groups are flattened rather than wrapped */}
        {getMenuGroups(availableRasterTypes).flatMap(({ label, rasterTypes }) => [
          <GroupHeader key={label}>{label}</GroupHeader>,
          ...rasterTypes.map(rasterType => {
            return (
              <MenuItem
                key={rasterType}
                value={rasterType}
                disabled={!rasterDataAvailable && rasterType !== 'fuel'}
                sx={MENU_ITEM_SX}
              >
                <LayerLabel rasterType={rasterType} />
              </MenuItem>
            )
          })
        ])}
      </Select>
    </Box>
  )
}

export default RasterTypeDropdown
