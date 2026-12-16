import type { SafeError } from '../responses/contract.js';

type ErrorKind = 'unconfigured' | 'offline' | 'unauthorized' | 'invalid' | 'conflict' | 'unsupported' | 'service';

export class StudioError extends Error {
  readonly kind: ErrorKind;
  readonly retryable: boolean;

  constructor(kind: ErrorKind, message: string, retryable = false) {
    super(message);
    this.kind = kind;
    this.retryable = retryable;
  }
}

export const invalidContract = () => new StudioError('invalid', 'Tommy trả dữ liệu không đúng hợp đồng.');
export const disconnected = () => new StudioError('offline', 'Mất kết nối với Tommy. Có thể thử lại cùng lượt gửi.', true);

export function fromSafeError(error: SafeError, status?: number) {
  if (status === 401 || status === 403 || ['unauthenticated', 'forbidden'].includes(error.code)) {
    return new StudioError('unauthorized', 'Phiên Tommy không có quyền truy cập hoặc đã hết hạn.');
  }
  const kinds: Record<string, ErrorKind> = { unconfigured: 'unconfigured', conflict: 'conflict', stale_context: 'conflict', unsupported: 'unsupported' };
  return new StudioError(kinds[error.code] ?? 'service', error.safe_message, error.retryable);
}
