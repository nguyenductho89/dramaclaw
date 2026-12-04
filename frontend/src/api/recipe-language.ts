// SPDX-License-Identifier: Elastic-2.0
// Copyright (c) 2026 ClaymoreLab
import type { AssetLanguage } from "@/types/project";

/**
 * Language of the project whose canvas is open. Built-in recipes and skills have
 * an English version; the server reads it when a request says `language: "en"`.
 * Chinese stays the server default, so nothing is sent for it.
 */
let activeProjectLanguage: AssetLanguage | undefined;

export function setRecipeProjectLanguage(language: AssetLanguage | undefined): void {
  activeProjectLanguage = language;
}

export function recipeLanguageField(): { language?: "en" } {
  return activeProjectLanguage === "en" ? { language: "en" } : {};
}
