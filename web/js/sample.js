// These two excerpts are supplied by the user's PRD, not live retrieval results.
export const sampleResult = {
  demo: true,
  sampleCount: 1,
  dateRange: null,
  title: 'Kimi 的项目评测怎么问？',
  posts: [{
    id: '68f30741000000000303a03d',
    title: 'Kimi 搜推产运面经·一面',
    excerpt: true,
    sourceUrl: 'https://www.xiaohongshu.com/explore/68f30741000000000303a03d',
    metadata: {
      company: { text: 'Kimi', from: 'PRD 样例' },
      role: { text: '搜推产运', from: 'PRD 样例' },
      round: { text: '一面', from: 'PRD 样例' },
      duration: { text: '25min', from: 'PRD 样例' },
      outcome: { text: '已offer', from: '标题' },
      background: { text: '文转码找实习', from: '标题' }
    },
    events: [{
      id: 'A-1', round: '一面', questions: [
        { qid: 'A-1-3', no: '3', text: '3、对prompt的输出结果/项目的输出结果有哪些评测的维度？', hit: true, followUp: { target: 'A-1-2', relation: '系统分析' } },
        { qid: 'A-1-6', no: '6', text: '6、你做这个微信小程序的时候选择了Workflow的形式，为什么没有考虑用Agent？你觉得Agent和Workflow在应用层面有什么区别？', hit: false, followUp: { target: '简历项目', relation: '原文明确' } }
      ]
    }]
  }],
  claims: [{ text: '这篇面经直接追问了 prompt 或项目输出的评测维度。', citations: [{ postId: '68f30741000000000303a03d', qid: 'A-1-3' }] }],
  analysis: '可以先区分“输出质量”和“任务完成效果”。前者关注正确性、完整性、相关性，后者关注用户任务是否完成，以及耗时和成本。准备项目时，说明你如何挑选测试样本、如何判断结果好坏，再解释为什么这些指标适合你的场景。以上为演示性分析。',
  refinements: [],
  relaxations: []
};
