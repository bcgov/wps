import ChevronLeftRoundedIcon from '@mui/icons-material/ChevronLeftRounded'
import ChevronRightRoundedIcon from '@mui/icons-material/ChevronRightRounded'
import { Box, IconButton, Tooltip, Typography } from '@mui/material'
import { styled, useTheme } from '@mui/material/styles'
import type { ReactNode } from 'react'

const PANEL_WIDTH = '362px'

const CollapseButton = styled(IconButton)(({ theme }) => ({
  position: 'absolute',
  top: theme.spacing(1.5),
  right: theme.spacing(1.5),
  width: '30px',
  height: '30px',
  padding: 0,
  backgroundColor: 'white',
  border: '1px solid #b8c4d4',
  borderRadius: '4px',
  color: theme.palette.primary.main,
  '&:hover': {
    backgroundColor: '#f0f0f0'
  }
}))

const ExpandButton = styled(IconButton)(({ theme }) => ({
  position: 'absolute',
  top: theme.spacing(1.5),
  left: '100%',
  width: '30px',
  height: '30px',
  padding: 0,
  backgroundColor: theme.palette.primary.main,
  borderRadius: '0 4px 4px 0',
  boxShadow: theme.shadows[3],
  color: 'white',
  zIndex: 1000,
  '&:hover': {
    backgroundColor: theme.palette.primary.dark
  }
}))

const PanelContainer = styled(Box)(({ theme }) => ({
  position: 'relative',
  flexShrink: 0,
  backgroundColor: 'white',
  borderRight: `3px solid ${theme.palette.primary.main}`
}))

const PanelTitle = styled(Typography)(({ theme }) => ({
  fontSize: '22px',
  fontWeight: 'bold',
  color: theme.palette.primary.main
}))

const PanelSubtitle = styled(Typography)(({ theme }) => ({
  fontSize: '14px',
  marginTop: theme.spacing(0.5)
}))

interface SFMSInsightsSidePanelProps {
  title: string
  subtitle: string
  children?: ReactNode
  isCollapsed: boolean
  setIsCollapsed: React.Dispatch<React.SetStateAction<boolean>>
}

const SFMSInsightsSidePanel = ({
  title,
  subtitle,
  children,
  isCollapsed,
  setIsCollapsed
}: SFMSInsightsSidePanelProps) => {
  const theme = useTheme()
  return (
    <PanelContainer data-testid="sfms-insights-side-panel" sx={{ width: isCollapsed ? 0 : PANEL_WIDTH }}>
      {/* hide rather than unmount so children keep their state when the panel is closed */}
      <Box sx={{ display: isCollapsed ? 'none' : 'flex', flexDirection: 'column', height: '100%' }}>
        <Box sx={{ flexShrink: 0, paddingY: theme.spacing(2), paddingLeft: theme.spacing(2) }}>
          <PanelTitle variant="h2">{title}</PanelTitle>
          <PanelSubtitle>{subtitle}</PanelSubtitle>
        </Box>
        <Box sx={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>{children}</Box>
      </Box>
      {isCollapsed ? (
        <Tooltip key="expand" title="Show panel" placement="right">
          <ExpandButton aria-label="Show panel" onClick={() => setIsCollapsed(false)}>
            <ChevronRightRoundedIcon fontSize="small" />
          </ExpandButton>
        </Tooltip>
      ) : (
        <Tooltip key="collapse" title="Hide panel">
          <CollapseButton aria-label="Hide panel" onClick={() => setIsCollapsed(true)}>
            <ChevronLeftRoundedIcon fontSize="small" />
          </CollapseButton>
        </Tooltip>
      )}
    </PanelContainer>
  )
}

export default SFMSInsightsSidePanel
