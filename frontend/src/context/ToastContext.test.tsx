import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { ToastProvider, useToast } from './ToastContext'

function Trigger() {
  const { toast } = useToast()
  return (
    <button
      type="button"
      onClick={() => {
        toast('Saved successfully', 'success')
        toast('Something broke', 'error')
      }}
    >
      notify
    </button>
  )
}

describe('ToastProvider', () => {
  it('shows toasts with their tone and lets them be dismissed', async () => {
    render(
      <ToastProvider>
        <Trigger />
      </ToastProvider>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'notify' }))
    expect(screen.getByText('Saved successfully')).toBeInTheDocument()
    expect(screen.getByText('Something broke')).toBeInTheDocument()
    const [first] = screen.getAllByLabelText('Dismiss notification')
    await userEvent.click(first)
    expect(screen.queryByText('Saved successfully')).not.toBeInTheDocument()
    expect(screen.getByText('Something broke')).toBeInTheDocument()
  })

  it('rejects use outside the provider', () => {
    // React logs the thrown error; the assertion is the throw itself.
    const Boom = () => {
      useToast()
      return null
    }
    expect(() => render(<Boom />)).toThrow(/inside ToastProvider/)
  })
})
