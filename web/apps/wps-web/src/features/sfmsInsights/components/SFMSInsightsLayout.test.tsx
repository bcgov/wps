import { fireEvent, render, screen } from '@testing-library/react'
import SFMSInsightsLayout from './SFMSInsightsLayout'

describe('SFMSInsightsLayout', () => {
  it('should hide the controls but keep the main content when the side panel is collapsed', () => {
    render(
      <SFMSInsightsLayout title="Map" subtitle="Single Date Metrics" controls={<div>Controls</div>}>
        <div>Main content</div>
      </SFMSInsightsLayout>
    )
    expect(screen.getByText('Controls')).toBeVisible()
    expect(screen.getByText('Main content')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Hide panel' }))
    expect(screen.getByText('Controls')).not.toBeVisible()
    expect(screen.getByText('Main content')).toBeVisible()

    fireEvent.click(screen.getByRole('button', { name: 'Show panel' }))
    expect(screen.getByText('Controls')).toBeVisible()
  })
})
