import { fireEvent, render, screen } from '@testing-library/react'
import SFMSInsightsSidePanel from './SFMSInsightsSidePanel'

describe('SFMSInsightsSidePanel', () => {
  it('should only show the collapse button when expanded', () => {
    const setIsCollapsed = vi.fn()
    render(
      <SFMSInsightsSidePanel
        title="Map"
        subtitle="Single Date Metrics"
        isCollapsed={false}
        setIsCollapsed={setIsCollapsed}
      />
    )
    expect(screen.queryByRole('button', { name: 'Show panel' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Hide panel' }))
    expect(setIsCollapsed).toHaveBeenCalledTimes(1)
    expect(setIsCollapsed).toHaveBeenCalledWith(true)
  })

  it('should only show the expand button when collapsed', () => {
    const setIsCollapsed = vi.fn()
    render(
      <SFMSInsightsSidePanel
        title="Map"
        subtitle="Single Date Metrics"
        isCollapsed={true}
        setIsCollapsed={setIsCollapsed}
      />
    )
    expect(screen.queryByRole('button', { name: 'Hide panel' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Show panel' }))
    expect(setIsCollapsed).toHaveBeenCalledTimes(1)
    expect(setIsCollapsed).toHaveBeenCalledWith(false)
  })

  it('should show children when expanded and hide them without unmounting when collapsed', () => {
    const { rerender } = render(
      <SFMSInsightsSidePanel title="Map" subtitle="Single Date Metrics" isCollapsed={false} setIsCollapsed={vi.fn()}>
        <div>Panel content</div>
      </SFMSInsightsSidePanel>
    )
    const content = screen.getByText('Panel content')
    expect(content).toBeVisible()

    rerender(
      <SFMSInsightsSidePanel title="Map" subtitle="Single Date Metrics" isCollapsed={true} setIsCollapsed={vi.fn()}>
        <div>Panel content</div>
      </SFMSInsightsSidePanel>
    )
    expect(screen.getByText('Panel content')).toBe(content)
    expect(content).not.toBeVisible()
  })

  it('should show the title and subtitle', () => {
    render(
      <SFMSInsightsSidePanel title="Map" subtitle="Single Date Metrics" isCollapsed={false} setIsCollapsed={vi.fn()} />
    )
    expect(screen.getByRole('heading', { name: 'Map' })).toBeVisible()
    expect(screen.getByText('Single Date Metrics')).toBeVisible()
  })
})
