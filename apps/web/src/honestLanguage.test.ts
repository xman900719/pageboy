import { describe, expect, it } from 'vitest'
import { dishonestLearningClaims } from './honestLanguage'

describe('学习目标与成绩承诺边界', () => {
  it.each(['我的提分挑战', '优先赢分机会', '真实进步战绩', '目标提高三分，每天练习20分钟', '不作中考分数预测', '不足以判断，不预测下次考试成绩', '不是能力值'])('允许方向与诚实缺证据说明：%s', text => {
    expect(dishonestLearningClaims(text)).toEqual([])
  })
  it.each(['保证提高 5 分。', '预计下次提分 5 分。', '预计下次考 90 分。', '一定提高 5 分。', '保证追回 10 分。', '保证提高五分', '预计下次考九十分', '保证提分', '必涨', '保底得分', '预计下次提高 10 分', '预计追回 X 分', '免责声明：不作预测。预计下次提高 5 分', '极易追回10分', '极易追回', '能追回三分', '轻松追回十五分', '可追回两分', '预测下次考90分', '能力值85'])('拒绝承诺（免责声明不能豁免）：%s', text => {
    expect(dishonestLearningClaims(text).length).toBeGreaterThan(0)
  })
})
