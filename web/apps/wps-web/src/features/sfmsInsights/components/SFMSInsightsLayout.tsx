import { Box, useMediaQuery, useTheme } from '@mui/material'
import { type ReactNode, useState } from 'react'
import SFMSInsightsSidePanel from '@/features/sfmsInsights/components/SFMSInsightsSidePanel'

interface SFMSInsightsLayoutProps {
  title: string
  subtitle: string
  /** The side panel's content consisting of sections with controls. */
  controls?: ReactNode
  /** The main content, displayed beside the side panel. */
  children: ReactNode
}

const SFMSInsightsLayout = ({ title, subtitle, controls, children }: SFMSInsightsLayoutProps) => {
  const theme = useTheme()
  // noSsr gives the real match on the first render, which the initial state below depends on
  const isSmallScreen = useMediaQuery(theme.breakpoints.down('md'))
  // only the initial state, so resizing or rotating the screen doesn't override the user's choice
  const [isSidePanelCollapsed, setIsSidePanelCollapsed] = useState<boolean>(isSmallScreen)

  return (
    <Box sx={{ flex: 1, minHeight: 0, display: 'flex' }}>
      <SFMSInsightsSidePanel
        title={title}
        subtitle={subtitle}
        isCollapsed={isSidePanelCollapsed}
        setIsCollapsed={setIsSidePanelCollapsed}
      >
        {controls}
      </SFMSInsightsSidePanel>
      <Box sx={{ flex: 1, minWidth: 0, position: 'relative' }}>{children}</Box>
    </Box>
  )
}

export default SFMSInsightsLayout
