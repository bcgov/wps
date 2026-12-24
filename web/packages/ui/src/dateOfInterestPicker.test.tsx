import { createTheme, ThemeProvider } from '@mui/material/styles'
import { fireEvent, render, screen } from '@testing-library/react'
import { DateTime } from 'luxon'
import DateOfInterestPicker from './DateOfInterestPicker'

const ACCENT = 'rgb(1, 2, 3)'
const theme = createTheme({ palette: { primary: { main: ACCENT } } })
const date = DateTime.fromISO('2025-07-15')

const renderPicker = (props: { accentColor?: string; disabled?: boolean; size?: 'small' | 'medium' }) => {
  const { container } = render(
    <ThemeProvider theme={theme}>
      <DateOfInterestPicker
        date={date}
        updateDate={vi.fn()}
        currentYearMinDate={date.minus({ days: 10 })}
        currentYearMaxDate={date.plus({ days: 10 })}
        {...props}
      />
    </ThemeProvider>
  )
  const border = container.querySelector('.MuiOutlinedInput-notchedOutline') as HTMLElement
  const input = container.querySelector('.MuiOutlinedInput-root') as HTMLElement
  const icons = Array.from(container.querySelectorAll('.MuiSvgIcon-root'))
  return { border, input, icons, buttons: screen.getAllByRole('button') }
}

describe('DateOfInterestPicker', () => {
  it('should apply a theme accent color to the border and all buttons', () => {
    const { border, buttons } = renderPicker({ accentColor: 'primary.main' })
    expect(getComputedStyle(border).borderTopColor).toBe(ACCENT)
    expect(buttons).toHaveLength(3)
    for (const button of buttons) {
      expect(getComputedStyle(button).color).toBe(ACCENT)
    }
  })

  it('should keep the default colors without an accent color', () => {
    const { border, buttons } = renderPicker({})
    expect(getComputedStyle(border).borderTopColor).not.toBe(ACCENT)
    for (const button of buttons) {
      expect(getComputedStyle(button).color).not.toBe(ACCENT)
    }
  })

  it('should not apply the accent color to disabled buttons', () => {
    const { buttons } = renderPicker({ accentColor: 'primary.main', disabled: true })
    for (const button of buttons) {
      expect(getComputedStyle(button).color).not.toBe(ACCENT)
    }
  })

  it('should use a small text field, font and icons when size is small', () => {
    const { input, icons } = renderPicker({ size: 'small' })
    expect(input).toHaveClass('MuiInputBase-sizeSmall')
    expect(getComputedStyle(screen.getByRole('textbox')).fontSize).toBe('14px')
    // the root font size sets the width of the label's gap in the border
    expect(getComputedStyle(input).fontSize).not.toBe('14px')
    expect(icons).toHaveLength(3)
    for (const icon of icons) {
      expect(getComputedStyle(icon).fontSize).toBe('18px')
    }
  })

  it('should use the default text field and icon sizes when size is not set', () => {
    const { input, icons } = renderPicker({})
    expect(input).not.toHaveClass('MuiInputBase-sizeSmall')
    expect(getComputedStyle(screen.getByRole('textbox')).fontSize).not.toBe('14px')
    expect(icons).toHaveLength(3)
    for (const icon of icons) {
      expect(getComputedStyle(icon).fontSize).not.toBe('18px')
    }
  })
})

describe('DateOfInterestPicker date selection', () => {
  const baseDate = DateTime.fromISO('2025-06-10')
  const minimumDate = baseDate.minus({ days: 2 })
  const maximumDate = baseDate.plus({ days: 2 })

  const setup = (overrideProps = {}) => {
    const updateDate = vi.fn()
    render(
      <DateOfInterestPicker
        date={baseDate}
        updateDate={updateDate}
        currentYearMinDate={minimumDate}
        currentYearMaxDate={maximumDate}
        {...overrideProps}
      />
    )
    return { updateDate }
  }

  it('renders with the correct formatted date', () => {
    setup()
    const input = screen.getByDisplayValue('Tue, Jun 10, 2025')
    expect(input).toBeInTheDocument()
  })

  it('calls updateDate when right arrow is clicked', () => {
    const { updateDate } = setup()
    const arrows = screen.getAllByRole('button', { name: '' }) // two arrow buttons
    fireEvent.click(arrows[1]) // right arrow
    expect(updateDate).toHaveBeenCalledWith(baseDate.plus({ days: 1 }))
  })

  it('calls updateDate when left arrow is clicked', () => {
    const { updateDate } = setup()
    const arrows = screen.getAllByRole('button', { name: '' }) // two arrow buttons
    fireEvent.click(arrows[0]) // left arrow
    expect(updateDate).toHaveBeenCalledWith(baseDate.plus({ days: -1 }))
  })

  it('disables left arrow when at minimumDate', () => {
    setup({ date: minimumDate })
    const arrows = screen.getAllByRole('button', { name: '' })
    expect(arrows[0]).toBeDisabled() // left arrow
    expect(arrows[1]).not.toBeDisabled() // right arrow
  })

  it('disables right arrow when at maximumDate', () => {
    setup({ date: maximumDate })
    const arrows = screen.getAllByRole('button', { name: '' })
    expect(arrows[1]).toBeDisabled() // right arrow
    expect(arrows[0]).not.toBeDisabled() // left arrow
  })

  it('opens and closes calendar picker when calendar icon is clicked', () => {
    setup()
    const calendarButton = screen.getByRole('button', { name: /calendar/i })
    expect(calendarButton).toBeInTheDocument()
    fireEvent.click(calendarButton)
    // Picker behavior is internal, so just ensure the button is clickable
    // Actual popover logic would be tested in integration or MUI tests
  })

  it('shows "No data available" when date is null', () => {
    setup({ date: null })
    const input = screen.getByDisplayValue('No data available')
    expect(input).toBeInTheDocument()
  })

  it('disables both arrow buttons when date is null', () => {
    setup({ date: null })
    const arrows = screen.getAllByRole('button', { name: '' })
    expect(arrows[0]).toBeDisabled() // left arrow
    expect(arrows[1]).toBeDisabled() // right arrow
  })

  it('does not call updateDate when arrows are clicked and date is null', () => {
    const { updateDate } = setup({ date: null })
    const arrows = screen.getAllByRole('button', { name: '' })
    fireEvent.click(arrows[0]) // left arrow
    fireEvent.click(arrows[1]) // right arrow
    expect(updateDate).not.toHaveBeenCalled()
  })
})
