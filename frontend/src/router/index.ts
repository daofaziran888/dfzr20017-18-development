import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import VerificationPackagesView from '@/views/VerificationPackagesView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    {
      path: '/verification-packages',
      name: 'verification-packages',
      component: VerificationPackagesView,
    },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
