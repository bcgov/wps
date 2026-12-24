import { createTheme, ThemeProvider } from '@mui/material/styles'
import { fireEvent, render, screen } from '@testing-library/react'
import { RunType } from '@wps/api/runType'
import RunTypeDropdown from './RunTypeDropdown'

describe('RunTypeDropdown', () => {
  it('shows actuals and forecasts', () => {
    render(<RunTypeDropdown selectedRunType={RunType.ACTUAL} setSelectedRunType={vi.fn()} />)

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }))

    expect(screen.getByRole('option', { name: 'Actual' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Forecast' })).toBeInTheDocument()
  })

  it('updates the selected run type', () => {
    const setSelectedRunType = vi.fn()
    render(<RunTypeDropdown selectedRunType={RunType.ACTUAL} setSelectedRunType={setSelectedRunType} />)

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Source' }))
    fireEvent.click(screen.getByRole('option', { name: 'Forecast' }))

    expect(setSelectedRunType).toHaveBeenCalledWith(RunType.FORECAST)
  })

  it('uses the primary color for the border and arrow, and a 14px font', () => {
    const primary = 'rgb(1, 2, 3)'
    const { container } = render(
      <ThemeProvider theme={createTheme({ palette: { primary: { main: primary } } })}>
        <RunTypeDropdown selectedRunType={RunType.ACTUAL} setSelectedRunType={vi.fn()} />
      </ThemeProvider>
    )
    const border = container.querySelector('.MuiOutlinedInput-notchedOutline') as HTMLElement
    const arrow = container.querySelector('.MuiSelect-icon') as HTMLElement

    expect(getComputedStyle(border).borderTopColor).toBe(primary)
    expect(getComputedStyle(arrow).color).toBe(primary)
    expect(getComputedStyle(screen.getByRole('combobox')).fontSize).toBe('14px')
  })
})
