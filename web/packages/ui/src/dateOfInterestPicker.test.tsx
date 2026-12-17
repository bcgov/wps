import { createTheme, ThemeProvider } from '@mui/material/styles'
import { render, screen } from '@testing-library/react'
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
