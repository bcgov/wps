import { fireEvent, render, screen } from '@testing-library/react'
import HourDropdown from './HourDropdown'

describe('HourDropdown', () => {
  it('should list every hour from 00:00 to 23:00', () => {
    render(<HourDropdown selectedHour={null} setSelectedHour={vi.fn()} />)
    expect(screen.getByRole('combobox')).toHaveTextContent('--:--')

    fireEvent.mouseDown(screen.getByRole('combobox'))
    const options = screen.getAllByRole('option')
    expect(options).toHaveLength(24)
    expect(options[0]).toHaveTextContent('00:00')
    expect(options[23]).toHaveTextContent('23:00')
  })

  it('should select midnight as hour 0', () => {
    const setSelectedHour = vi.fn()
    render(<HourDropdown selectedHour={13} setSelectedHour={setSelectedHour} />)
    expect(screen.getByRole('combobox')).toHaveTextContent('13:00')

    fireEvent.mouseDown(screen.getByRole('combobox'))
    fireEvent.click(screen.getByRole('option', { name: '00:00' }))
    expect(setSelectedHour).toHaveBeenCalledWith(0)
  })

  it('should show the placeholder instead of the selected hour when disabled', () => {
    render(<HourDropdown selectedHour={13} setSelectedHour={vi.fn()} disabled />)
    expect(screen.getByRole('combobox')).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('combobox')).toHaveTextContent('--:--')
  })
})
