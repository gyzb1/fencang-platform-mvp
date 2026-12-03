// 草稿、元数据与刷新动作（main.jsx 提供，各页面使用）
import { createContext, useContext } from "react";

export const ConfigCtx = createContext(null);
export const useConfig = () => useContext(ConfigCtx);
