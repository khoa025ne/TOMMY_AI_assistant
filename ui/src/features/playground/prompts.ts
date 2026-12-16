import type { Mode, Role } from '../responses/contract.js';

export const modes = ['guide', 'assistant'] as const;
export const modeLabels = { guide: 'Hướng dẫn', assistant: 'Trợ lý' };
export const roleLabels = { PM: 'Quản lý dự án', SUP: 'Giám sát hiện trường' };

const samples = {
  PM: {
    guide: [
      ['Theo dõi tiến độ dự án', 'Hướng dẫn em kiểm tra tiến độ dự án.'],
      ['Kiểm tra đợt khảo sát', 'Hướng dẫn cách đối chiếu hồ sơ một đợt khảo sát.'],
      ['Rà soát đề xuất sửa chữa', 'Cho tôi các bước rà soát đề xuất sửa chữa.'],
      ['Bàn giao cho đội khảo sát', 'Hướng dẫn bàn giao công việc cho OP trên Mobile.'],
    ],
    assistant: [
      ['Tóm tắt tiến độ dự án', 'Tóm tắt tiến độ và các mốc còn thiếu dữ liệu của dự án.'],
      ['Việc nào đang bị chặn?', 'Tổng hợp công việc đang chờ và lý do bị chặn.'],
      ['Tình hình khảo sát Drone', 'Tóm tắt hồ sơ khảo sát Drone và các nguồn xác minh.'],
      ['Soạn lời bàn giao', 'Soạn bản nháp bàn giao cho OP để tôi xem lại.'],
    ],
  },
  SUP: {
    guide: [
      ['Đối chiếu kết quả hiện trường', 'Hướng dẫn đối chiếu kết quả hiện trường với hồ sơ công việc.'],
      ['Kiểm tra chứng cứ', 'Hướng dẫn kiểm tra chứng cứ trước khi nghiệm thu.'],
      ['Theo dõi nhiệm vụ khảo sát', 'Hướng dẫn theo dõi trạng thái nhiệm vụ khảo sát.'],
      ['Bàn giao cho đội thi công', 'Hướng dẫn chuẩn bị bàn giao từ Web cho Crew trên Mobile.'],
    ],
    assistant: [
      ['Việc hiện trường cần xử lý', 'Tóm tắt các việc hiện trường đang chờ xử lý.'],
      ['Hồ sơ thiếu chứng cứ nào?', 'Kiểm tra hồ sơ hiện trường và chỉ ra chứng cứ chưa có.'],
      ['Xem trạng thái nghiệm thu', 'Tóm tắt các mốc nghiệm thu và dữ liệu còn thiếu.'],
      ['Soạn lời bàn giao cho Crew', 'Soạn bản nháp bàn giao hiện trường cho Crew để tôi duyệt nội dung.'],
    ],
  },
} satisfies Record<Role, Record<Mode, string[][]>>;

export function samplesFor(role: Role, mode: Mode) {
  return samples[role][mode].map(([title, prompt]) => ({ title, prompt }));
}
