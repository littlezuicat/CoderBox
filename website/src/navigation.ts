import { getPermalink } from './utils/permalinks';

const REPO = 'https://github.com/littlezuicat/CoderBox';

export const headerData = {
  position: 'left',
  links: [
    { text: 'SSH 演示', href: getPermalink('/#demo') },
    { text: '功能', href: getPermalink('/#features') },
    { text: '常见问题', href: getPermalink('/#faq') },
    { text: '下载', href: getPermalink('/download') },
  ],
  actions: [{ text: '免费下载', href: getPermalink('/download') }],
};

export const footerData = {
  links: [
    {
      title: '产品',
      links: [
        { text: 'SSH 演示', href: getPermalink('/#demo') },
        { text: '功能一览', href: getPermalink('/#features') },
        { text: '下载', href: getPermalink('/download') },
      ],
    },
    {
      title: '开源',
      links: [
        { text: 'GitHub 仓库', href: REPO },
        { text: '版本发布', href: `${REPO}/releases` },
        { text: '反馈问题', href: `${REPO}/issues` },
        { text: 'GPL-3.0 许可证', href: `${REPO}/blob/main/LICENSE` },
      ],
    },
    {
      title: '了解',
      links: [
        { text: '常见问题', href: getPermalink('/#faq') },
        { text: '隐私说明', href: getPermalink('/privacy') },
      ],
    },
  ],
  secondaryLinks: [],
  socialLinks: [{ ariaLabel: 'GitHub', icon: 'tabler:brand-github', href: REPO }],
  footNote: `
    <span class="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
      <span>码境工具箱 CoderBox · 以 <a class="underline" href="${REPO}/blob/main/LICENSE">GPL-3.0</a> 开源 · © 2026 zuicat.cn</span>
      <span class="text-slate-300 dark:text-slate-600">·</span>
      <a class="inline-flex items-center gap-1.5 hover:underline" href="https://beian.miit.gov.cn/" target="_blank" rel="noopener">
        <img src="/gongan.webp" alt="" width="18" height="18" class="inline-block h-[18px] w-[18px] shrink-0" />
        <span>辽ICP备2021011065号-1</span>
      </a>
    </span>
  `,
};
