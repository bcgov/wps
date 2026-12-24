import ArrowDropDownRoundedIcon from '@mui/icons-material/ArrowDropDownRounded'
import ArrowDropUpRoundedIcon from '@mui/icons-material/ArrowDropUpRounded'
import {
  Box,
  Grid,
  Icon,
  IconButton,
  List,
  ListItem,
  ListItemIcon,
  ListItemText,
  Tooltip,
  Typography,
  useMediaQuery,
  useTheme
} from '@mui/material'
import { styled } from '@mui/material/styles'
import { useState } from 'react'
import { type ColourBreak, NON_FUEL_COLOUR_BREAKS, RASTER_CONFIG, type RasterType } from './rasterConfig'

// Only descendants of the full screen element are displayed, so tooltips can't be portalled to the document body.
const TOOLTIP_SLOT_PROPS = { popper: { disablePortal: true } }

const LegendGrid = styled(Grid)({
  position: 'absolute',
  bottom: '1rem',
  right: '1rem',
  display: 'flex',
  flexDirection: 'column',
  minWidth: '200px',
  backgroundColor: '#fffafa',
  border: '2px solid black',
  padding: '0 0.5rem',
  zIndex: 1000
})

const CollapseButton = styled(IconButton)(({ theme }) => ({
  width: '30px',
  height: '30px',
  flexShrink: 0,
  marginTop: '0.5rem',
  padding: 0,
  backgroundColor: '#fffafa',
  border: '1px solid #c4c4c4',
  borderRadius: '6px',
  color: theme.palette.primary.main,
  '&:hover': {
    backgroundColor: '#f0f0f0'
  }
}))

const ExpandButton = styled(IconButton)(({ theme }) => ({
  position: 'absolute',
  bottom: '1rem',
  right: 0,
  width: '30px',
  height: '30px',
  padding: 0,
  backgroundColor: theme.palette.primary.main,
  borderRadius: '6px 0 0 6px',
  boxShadow: theme.shadows[3],
  color: 'white',
  zIndex: 1000,
  '&:hover': {
    backgroundColor: theme.palette.primary.dark
  }
}))

const LegendHeader = styled(Box)({
  display: 'flex',
  alignItems: 'flex-start',
  justifyContent: 'space-between'
})

const LegendTitle = styled(Typography)({
  fontVariant: 'h1',
  fontSize: '1.2rem',
  fontWeight: 'bold',
  flexGrow: 1,
  margin: '0.8rem 0.6rem'
})

const LegendSymbol = styled(Icon)({
  width: '2.5rem',
  height: '1rem'
})

interface RasterLegendProps {
  rasterType: RasterType
}

const RasterLegend = ({ rasterType }: RasterLegendProps) => {
  const theme = useTheme()
  const isSmallScreen = useMediaQuery(theme.breakpoints.down('md'))
  // only the initial state, so resizing or rotating the screen doesn't override the user's choice
  const [isCollapsed, setIsCollapsed] = useState<boolean>(isSmallScreen)
  const { label, colourBreaks, group } = RASTER_CONFIG[rasterType]
  const legendBreaks = group === 'fbp' ? [...colourBreaks, ...NON_FUEL_COLOUR_BREAKS] : colourBreaks

  if (isCollapsed) {
    return (
      <Tooltip title="Show legend" placement="left" slotProps={TOOLTIP_SLOT_PROPS}>
        <ExpandButton aria-label="Show legend" onClick={() => setIsCollapsed(false)}>
          <ArrowDropUpRoundedIcon fontSize="small" />
        </ExpandButton>
      </Tooltip>
    )
  }

  return (
    <LegendGrid>
      <LegendHeader>
        <LegendTitle align="center" gutterBottom>
          {label}
        </LegendTitle>
        <Tooltip title="Hide legend" slotProps={TOOLTIP_SLOT_PROPS}>
          <CollapseButton aria-label="Hide legend" onClick={() => setIsCollapsed(true)}>
            <ArrowDropDownRoundedIcon fontSize="small" />
          </CollapseButton>
        </Tooltip>
      </LegendHeader>
      <List dense={true} sx={{ padding: 0 }}>
        {legendBreaks.map((colourBreak: ColourBreak) => (
          <ListItem disablePadding key={colourBreak.label}>
            <ListItemIcon>
              <LegendSymbol sx={{ backgroundColor: colourBreak.colour }} />
            </ListItemIcon>
            <ListItemText sx={{ pl: 1 }}>{colourBreak.label}</ListItemText>
          </ListItem>
        ))}
      </List>
    </LegendGrid>
  )
}

export default RasterLegend
