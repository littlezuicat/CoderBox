import { getPermalink } from './utils/permalinks';

const REPO = 'https://github.com/littlezuicat/CoderBox';

export const headerData = {
  links: [
    { text: '演示', href: getPermalink('/#demo') },
    { text: '功能', href: getPermalink('/#features') },
    { text: '命令行', href: getPermalink('/#cli') },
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
        { text: '在线演示', href: getPermalink('/#demo') },
        { text: '功能一览', href: getPermalink('/#features') },
        { text: '命令行 coderland', href: getPermalink('/#cli') },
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
  socialLinks: [{ ariaLabel: 'GitHub', icon: 'tabler:brand-github', href: REPO }],
  footNote: `
    码境工具箱 CoderBox · 以 <a class="underline" href="${REPO}/blob/main/LICENSE">GPL-3.0</a> 开源 · © 2026 zuicat.cn
  `,
};
