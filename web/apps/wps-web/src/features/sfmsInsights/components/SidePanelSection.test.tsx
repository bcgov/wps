import { fireEvent, render, screen } from '@testing-library/react'
import SidePanelSection from './SidePanelSection'

describe('SidePanelSection', () => {
  it('should be expanded by default and toggle when the header is clicked', () => {
    render(
      <SidePanelSection title="Export" icon={<span data-testid="icon" />}>
        Section content
      </SidePanelSection>
    )
    const header = screen.getByRole('button', { name: 'Export' })
    expect(screen.getByTestId('icon')).toBeInTheDocument()
    expect(screen.getByText('Section content')).toBeInTheDocument()
    expect(header).toHaveAttribute('aria-expanded', 'true')

    fireEvent.click(header)
    expect(header).toHaveAttribute('aria-expanded', 'false')
  })

  it('should start collapsed when defaultExpanded is false', () => {
    render(
      <SidePanelSection title="Export" icon={null} defaultExpanded={false}>
        Section content
      </SidePanelSection>
    )
    expect(screen.getByRole('button', { name: 'Export' })).toHaveAttribute('aria-expanded', 'false')
  })
})
