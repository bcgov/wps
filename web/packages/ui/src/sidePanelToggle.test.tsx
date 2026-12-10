import { render, screen } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { vi } from 'vitest'
import SidePanelToggle from './SidePanelToggle'

describe('SidePanelToggle', () => {
  it('requests toggles and preserves focus when the controlled state changes', async () => {
    const user = userEvent.setup()
    const onToggle = vi.fn()
    const { rerender } = render(<SidePanelToggle collapsed={false} onToggle={onToggle} panelId="test-panel" />)
    const button = screen.getByRole('button', { name: 'Hide side panel' })
    expect(button).toHaveAttribute('aria-expanded', 'true')
    expect(button).toHaveAttribute('aria-controls', 'test-panel')

    await user.click(button)
    expect(onToggle).toHaveBeenCalledTimes(1)
    expect(button).toHaveAccessibleName('Hide side panel')

    rerender(<SidePanelToggle collapsed={true} onToggle={onToggle} panelId="test-panel" />)
    expect(screen.getByRole('button', { name: 'Show side panel' })).toBe(button)
    expect(button).toHaveAttribute('aria-expanded', 'false')
    expect(button).toHaveAttribute('aria-controls', 'test-panel')
    expect(button).toHaveFocus()

    await user.keyboard('{Enter}')
    expect(onToggle).toHaveBeenCalledTimes(2)
  })
})
