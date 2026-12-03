// Dấu trạng thái của từng yêu cầu trên thẻ màn hình (tab Tester) và trong báo cáo HTML.
export const REQUIREMENT_LEGEND = [
  { status: 'ok', icon: '✅', label: 'Đạt: có mã đúng yêu cầu, kèm dẫn chứng file/dòng' },
  { status: 'issue', icon: '❌', label: 'Lỗi: có dẫn chứng mã làm sai yêu cầu' },
  { status: 'unknown', icon: '❔', label: 'Chưa kiểm được: AI chưa chạy hoặc chưa đủ bằng chứng, không có nghĩa là app sai' },
  { status: 'na', icon: '➖', label: 'Không áp dụng cho app này' },
];

export const REQUIREMENT_ICONS = Object.fromEntries(REQUIREMENT_LEGEND.map((item) => [item.status, item.icon]));
