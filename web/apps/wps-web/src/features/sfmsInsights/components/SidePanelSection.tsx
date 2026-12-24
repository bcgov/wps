import ArrowDropDownRoundedIcon from '@mui/icons-material/ArrowDropDownRounded'
import { Accordion, AccordionDetails, AccordionSummary, Box, Typography } from '@mui/material'
import { styled } from '@mui/material/styles'
import type { ReactNode } from 'react'
import { SECTION_HEADER_BACKGROUND } from '@/features/sfmsInsights/components/sidePanelControlStyles'

const BORDER = '1px solid #c5cfdf'

const SectionAccordion = styled(Accordion)({
  borderBottom: BORDER,
  '&::before': {
    display: 'none'
  }
})

const SectionSummary = styled(AccordionSummary)(({ theme }) => ({
  flexDirection: 'row-reverse',
  gap: '12px',
  minHeight: '35px',
  padding: '0 12px',
  backgroundColor: SECTION_HEADER_BACKGROUND,
  borderTop: BORDER,
  borderBottom: BORDER,
  color: theme.palette.primary.main,
  '& .MuiAccordionSummary-content': {
    alignItems: 'center',
    gap: '10px',
    margin: 0
  },
  // point right when collapsed and down when expanded
  '& .MuiAccordionSummary-expandIconWrapper': {
    color: 'inherit',
    transform: 'rotate(-90deg)'
  },
  '& .MuiAccordionSummary-expandIconWrapper.Mui-expanded': {
    transform: 'none'
  }
}))

const SectionTitle = styled(Typography)({
  fontSize: '14px',
  fontWeight: 'bold',
  letterSpacing: '1.4px',
  textTransform: 'uppercase'
})

interface SidePanelSectionProps {
  title: string
  icon: ReactNode
  defaultExpanded?: boolean
  children: ReactNode
}

const SidePanelSection = ({ title, icon, defaultExpanded = true, children }: SidePanelSectionProps) => {
  return (
    <SectionAccordion defaultExpanded={defaultExpanded} disableGutters elevation={0} square>
      <SectionSummary expandIcon={<ArrowDropDownRoundedIcon fontSize="small" />}>
        <Box sx={{ display: 'flex', '& .MuiSvgIcon-root': { fontSize: '18px' } }}>{icon}</Box>
        <SectionTitle>{title}</SectionTitle>
      </SectionSummary>
      <AccordionDetails sx={{ padding: '16px 19px' }}>{children}</AccordionDetails>
    </SectionAccordion>
  )
}

export default SidePanelSection
