import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';

/**
 * Whether a panel's earlier request, whose answer never came, is over: Row-Bot
 * never got it, or is done with it. Then another one may go; before, a panel
 * refused every other request until the page was reloaded (U37). Throws while
 * Row-Bot can't be reached.
 */
export async function isOver(
  controller: Pick<ClientController, 'receipt'>,
  commandId: string,
): Promise<boolean> {
  try {
    return (await controller.receipt(commandId)).status !== 'admitting';
  } catch (cause) {
    if (clientError(cause).code === 'not_found') return true;
    throw cause;
  }
}
