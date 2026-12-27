import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";

import { GridOptimizedChargeChartComponent } from "./chart/chart";
import { SellToGridLimitChartComponent } from "./chart/sellToGridLimitChart.component";
import { FlatComponent } from "./flat/flat";
import { ControllerEssGridOptimizedChargeHistoryComponent } from "./new-navigation/new-navigation";
import { ControllerEssGridOptimizedChargeOverviewComponent as ControllerEssGridoptimizedChargeOverviewComponent } from "./overview/overview";

@NgModule({
    imports: [CommonModule, SharedModule],
    declarations: [
        FlatComponent,
        ControllerEssGridoptimizedChargeOverviewComponent,
        GridOptimizedChargeChartComponent,
        SellToGridLimitChartComponent,
        ControllerEssGridOptimizedChargeHistoryComponent,
    ],
    exports: [
        FlatComponent,
        ControllerEssGridoptimizedChargeOverviewComponent,
        GridOptimizedChargeChartComponent,
        SellToGridLimitChartComponent,
        ControllerEssGridOptimizedChargeHistoryComponent,
    ],
})
export class ControllerEssGridOptimizedCharge {}
