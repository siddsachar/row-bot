import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import DefaultModelPicker from './DefaultModelPicker';

it.each([
  ['local', 'lucide-hard-drive', 'Local · free'],
  ['remote', 'lucide-server', 'Free'],
  ['cloud', 'lucide-cloud', 'Pay per use'],
  ['unknown', null, 'Local · free'],
] as const)(
  'shows where the chosen model runs, and never calls another computer local (%s)',
  (execution_location, icon, cost) => {
    const ref = 'model:custom_openai_rack:qwen3.8';
    render(
      <MemoryRouter>
        <DefaultModelPicker
          ariaLabel="Main model"
          current={ref}
          options={[
            {
              selection_ref: ref,
              provider_id: 'custom_openai_rack',
              label: 'qwen3.8 - Rack server',
              source: 'saved_catalog',
              available: true,
              billing: cost === 'Pay per use' ? 'pay_per_use' : 'local',
              execution_location,
            },
          ]}
          onChoose={vi.fn()}
        />
      </MemoryRouter>,
    );
    expect(screen.getByText(`Rack server · ${cost}`)).toBeVisible();
    const icons = [
      ...screen
        .getByRole('button', { name: 'Main model' })
        .querySelectorAll('svg'),
    ].map((svg) => svg.getAttribute('class') ?? '');
    // The last one opens the list.
    expect(icons).toHaveLength(icon ? 2 : 1);
    if (icon) expect(icons[0]).toContain(icon);
  },
);
