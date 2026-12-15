import { fireEvent, render, screen } from '@testing-library/react'
import SFMSInsightsSidePanel from './SFMSInsightsSidePanel'

describe('SFMSInsightsSidePanel', () => {
  it('should only show the collapse button when expanded', () => {
    const setIsCollapsed = vi.fn()
    render(<SFMSInsightsSidePanel isCollapsed={false} setIsCollapsed={setIsCollapsed} />)
    expect(screen.queryByRole('button', { name: 'Show panel' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Hide panel' }))
    expect(setIsCollapsed).toHaveBeenCalledTimes(1)
    expect(setIsCollapsed).toHaveBeenCalledWith(true)
  })

  it('should only show the expand button when collapsed', () => {
    const setIsCollapsed = vi.fn()
    render(<SFMSInsightsSidePanel isCollapsed={true} setIsCollapsed={setIsCollapsed} />)
    expect(screen.queryByRole('button', { name: 'Hide panel' })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Show panel' }))
    expect(setIsCollapsed).toHaveBeenCalledTimes(1)
    expect(setIsCollapsed).toHaveBeenCalledWith(false)
  })
})
