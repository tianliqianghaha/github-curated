/** 全局状态：对比清单 + 我的技术栈 + 会话（需求文档 9.10 无缝切换）。 */
'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';

export interface CompareItem {
  repo_id: number;
  full_name: string;
}

export interface MyStack {
  language: string[];
  deployment: string;
  team_size: string;
  capability_tags: string[];
}

interface AppState {
  /** 对比清单，最多 4 个（9.7）*/
  compareList: CompareItem[];
  addToCompare: (item: CompareItem) => boolean;
  removeFromCompare: (repo_id: number) => void;
  clearCompare: () => void;
  isInCompare: (repo_id: number) => boolean;

  /** 我的技术栈：后续所有匹配自动叠加约束（7.5 场景3）*/
  myStack: MyStack | null;
  setMyStack: (stack: MyStack | null) => void;

  /** 会话 id：串联匹配 → 追问 → 反馈 */
  sessionId: string | null;
  setSessionId: (id: string) => void;

  /** 最近一次匹配的 intent，供「切换列表视图」等联动使用 */
  lastIntent: Record<string, unknown> | null;
  setLastIntent: (intent: Record<string, unknown> | null) => void;
}

export const MAX_COMPARE = 4;

export const useAppStore = create<AppState>()(
  persist(
    (set, get) => ({
      compareList: [],
      addToCompare: (item) => {
        const { compareList } = get();
        if (compareList.some((i) => i.repo_id === item.repo_id)) return true;
        if (compareList.length >= MAX_COMPARE) return false;
        set({ compareList: [...compareList, item] });
        return true;
      },
      removeFromCompare: (repo_id) =>
        set({ compareList: get().compareList.filter((i) => i.repo_id !== repo_id) }),
      clearCompare: () => set({ compareList: [] }),
      isInCompare: (repo_id) => get().compareList.some((i) => i.repo_id === repo_id),

      myStack: null,
      setMyStack: (stack) => set({ myStack: stack }),

      sessionId: null,
      setSessionId: (id) => set({ sessionId: id }),

      lastIntent: null,
      setLastIntent: (intent) => set({ lastIntent: intent }),
    }),
    {
      name: 'ghc-store',
      // 会话 id 和 intent 不持久化：刷新后重新开始，避免拿着过期会话去追问
      partialize: (state) => ({ compareList: state.compareList, myStack: state.myStack }),
    },
  ),
);
