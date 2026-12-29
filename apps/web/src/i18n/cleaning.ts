export default {
  已有清洗任务进行中: 'A cleaning task is already running',
  '正在读取清洗任务…': 'Loading cleaning tasks…',
  已选择: 'Selected',
  条样本: 'sample(s)',
  正在检查执行器: 'Checking worker',
  已按请求暂停: 'Paused on request',
  已按请求终止: 'Terminated on request',
  '程序中断，已保留检查点': 'Worker interrupted. Checkpoint saved.',
  '执行器启动失败，可重启': 'Worker failed to start. You can restart it.',
  '部分样本执行失败，可重启后重试': 'Some samples failed. Restart to retry.',
  未生成快照: 'No snapshot created',
  '（历史样本集）': ' (legacy sample set)',
  '已终止，未生成快照': 'Terminated without a snapshot',
  清洗进度: 'cleaning progress',
  清洗结果: 'Cleaning results',
  保留: 'Kept',
  '条 · 剔除': '· Rejected',
  条: '',
  '管理清洗任务，保留原始数据与每次检查结果。':
    'Manage cleaning tasks and keep the original data and all check results.',
  清洗任务: 'Cleaning tasks',
  清洗状态: 'Status',
  暂无清洗任务: 'No cleaning tasks yet',
  '选择已有快照，开始第一次清洗。': 'Select an existing snapshot to start cleaning.',
  '剔除样本时创建新快照，全部通过时沿用输入快照。':
    'A new snapshot is created if any samples are rejected. Otherwise, the input snapshot is reused. ',
  '该快照没有可直接提交的分支，请填写新分支名称。':
    'This snapshot has no writable branch. Enter a new branch name. ',
  '保留本次清洗记录，不自动发布版本。': 'Cleaning results are saved without publishing a release.',
  创建清洗任务: 'Create Cleaning Task',
  '选择输入快照和输出分支，提交后自动开始清洗。':
    'Choose an input snapshot and an output branch. Cleaning starts when you submit.',
  任务配置: 'Task settings',
  清洗规则: 'Cleaning rules',
  视频质量清洗: 'Video quality checks',
  '检查黑屏、清晰度、视频完整性、时间轴和重复文件。':
    'Check for black frames, blur, damaged videos, timeline issues and duplicate files.',
  '保留通过样本的原始视频与标注引用。':
    'Keep references to the original videos and annotations for accepted samples.',
  '保留本次清洗记录。': 'The cleaning record is kept.',
  提交数量: 'Submitted',
  通过数量: 'Accepted',
  不合格数量: 'Rejected',
  执行失败: 'Failed',
  '执行失败不计为不合格。重启会保留已完成的判定，并重试未完成样本。':
    'Failed checks do not count as rejections. Restarting keeps completed results and retries unfinished samples.',
  '终止清洗任务？': 'Terminate cleaning task?',
  '任务会在当前样本处理结束后终止，不生成结果快照。已保存的检查记录会保留。':
    'The task will stop after the current sample. Saved checks will be kept, but no snapshot will be created.',
};
